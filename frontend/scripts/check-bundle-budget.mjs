import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import zlib from "node:zlib";

export const BUDGETS = {
  entryJsGzipBytes: 250 * 1024,
  totalInitialJsGzipBytes: 420 * 1024,
  entryCssGzipBytes: 25 * 1024,
};

export const ORT_SPECIFIER_RE = /(?:^|\/)(?:ort[^/]*|.*onnxruntime.*)|\.wasm(?:\?|$)/i;

// Matches all static ES import forms including minified Rollup named/default/namespace/side-effect:
//   import"./chunk.js"
//   import a from"./chunk.js"
//   import*as a from"./chunk.js"
//   import{a as b,c}from"./chunk.js"
//   import a,{b}from"./chunk.js"
// Deliberately does NOT match dynamic `import("...")` or Vite's `__vite__mapDeps` arrays.
export const STATIC_IMPORT_RE =
  /\bimport\s*(?:(?:[\w$*]+(?:\s+as\s+[\w$]+)?|\{[^}]*\}|\s*,\s*)+\s*from\s*)?["']([^"']+)["']/g;

function kb(bytes) {
  return `${(bytes / 1024).toFixed(2)} KB`;
}

function measureFile(filePath) {
  const raw = fs.readFileSync(filePath);
  const gzip = zlib.gzipSync(raw);
  return { rawBytes: raw.length, gzipBytes: gzip.length, text: raw.toString("utf8") };
}

export function extractStaticImportSpecifiers(code) {
  const specifiers = [];
  STATIC_IMPORT_RE.lastIndex = 0;
  for (const match of code.matchAll(STATIC_IMPORT_RE)) {
    if (match[1]) specifiers.push(match[1]);
  }
  return specifiers;
}

export function checkBundleBudget(distDir = path.resolve(process.cwd(), "dist")) {
  const resolvedDist = path.resolve(distDir);
  const indexHtmlPath = path.join(resolvedDist, "index.html");
  const resolveDistAsset = (hrefOrSrc) => path.join(resolvedDist, hrefOrSrc.replace(/^\//, ""));

  if (!fs.existsSync(indexHtmlPath)) {
    return {
      ok: false,
      rows: [],
      entryJsGzip: 0,
      totalInitialJsRaw: 0,
      totalInitialJsGzip: 0,
      entryCssGzip: 0,
      failures: [`${indexHtmlPath} not found. Run \`pnpm build\` first.`],
    };
  }

  const html = fs.readFileSync(indexHtmlPath, "utf8");
  const failures = [];

  const scriptSrcs = [...html.matchAll(/<script\b[^>]*\bsrc=["']([^"']+)["'][^>]*>/gi)].map(
    (m) => m[1],
  );
  const preloadHrefs = [
    ...html.matchAll(
      /<link\b[^>]*\brel=["']modulepreload["'][^>]*\bhref=["']([^"']+)["'][^>]*>|<link\b[^>]*\bhref=["']([^"']+)["'][^>]*\brel=["']modulepreload["'][^>]*>/gi,
    ),
  ].map((m) => m[1] || m[2]);
  const cssHrefs = [
    ...html.matchAll(
      /<link\b[^>]*\brel=["']stylesheet["'][^>]*\bhref=["']([^"']+)["'][^>]*>|<link\b[^>]*\bhref=["']([^"']+)["'][^>]*\brel=["']stylesheet["'][^>]*>/gi,
    ),
  ].map((m) => m[1] || m[2]);

  for (const ref of [...scriptSrcs, ...preloadHrefs]) {
    if (ORT_SPECIFIER_RE.test(ref)) {
      failures.push(
        `ONNX leak in dist/index.html: initial script/modulepreload references "${ref}"`,
      );
    }
  }

  const initialJsRefs = [...new Set([...scriptSrcs, ...preloadHrefs])].filter(
    (ref) => ref.endsWith(".js") || ref.endsWith(".mjs"),
  );
  const entryJsRef = scriptSrcs.find((ref) => /\/index-[^/]+\.js$/i.test(ref)) ?? scriptSrcs[0];
  if (!entryJsRef) {
    failures.push("Could not locate entry JS script tag in dist/index.html");
  }

  let entryJsGzip = 0;
  let totalInitialJsRaw = 0;
  let totalInitialJsGzip = 0;
  const rows = [];
  const visitedJsPaths = new Set();
  const bfsQueue = [];

  for (const ref of initialJsRefs) {
    const absPath = resolveDistAsset(ref);
    if (!fs.existsSync(absPath)) {
      failures.push(`Missing initial JS asset referenced by index.html: ${ref}`);
      continue;
    }
    const { rawBytes, gzipBytes, text } = measureFile(absPath);
    totalInitialJsRaw += rawBytes;
    totalInitialJsGzip += gzipBytes;
    const isEntry = ref === entryJsRef;
    if (isEntry) entryJsGzip = gzipBytes;
    rows.push({ kind: isEntry ? "entry-js" : "preload-js", ref, rawBytes, gzipBytes });

    visitedJsPaths.add(absPath);
    bfsQueue.push({ ref, absPath, text });
  }

  while (bfsQueue.length > 0) {
    const { ref, absPath, text } = bfsQueue.shift();
    for (const specifier of extractStaticImportSpecifiers(text)) {
      if (ORT_SPECIFIER_RE.test(specifier)) {
        failures.push(`Static ONNX import leak from "${ref}" -> "${specifier}"`);
        continue;
      }
      if (!specifier.startsWith(".") && !specifier.startsWith("/")) continue;
      const targetPath = specifier.startsWith("/")
        ? resolveDistAsset(specifier)
        : path.resolve(path.dirname(absPath), specifier);
      if (
        !targetPath.startsWith(resolvedDist) ||
        visitedJsPaths.has(targetPath) ||
        !fs.existsSync(targetPath) ||
        !fs.statSync(targetPath).isFile()
      ) {
        continue;
      }
      if (!targetPath.endsWith(".js") && !targetPath.endsWith(".mjs")) continue;
      visitedJsPaths.add(targetPath);
      const nextText = fs.readFileSync(targetPath, "utf8");
      const nextRef = `/${path.relative(resolvedDist, targetPath).replaceAll(path.sep, "/")}`;
      bfsQueue.push({ ref: nextRef, absPath: targetPath, text: nextText });
    }
  }

  if (cssHrefs.length === 0) {
    failures.push("Could not locate any stylesheet <link> in dist/index.html");
  }
  let entryCssGzip = 0;
  for (const ref of cssHrefs) {
    const absPath = resolveDistAsset(ref);
    if (!fs.existsSync(absPath)) {
      failures.push(`Missing CSS asset referenced by index.html: ${ref}`);
      continue;
    }
    const { rawBytes, gzipBytes } = measureFile(absPath);
    entryCssGzip += gzipBytes;
    rows.push({ kind: "entry-css", ref, rawBytes, gzipBytes });
  }

  if (entryJsGzip > BUDGETS.entryJsGzipBytes) {
    failures.push(
      `Entry JS gzip (${kb(entryJsGzip)}) exceeds budget (${kb(BUDGETS.entryJsGzipBytes)})`,
    );
  }
  if (totalInitialJsGzip > BUDGETS.totalInitialJsGzipBytes) {
    failures.push(
      `Total initial JS gzip (${kb(totalInitialJsGzip)}) exceeds budget (${kb(BUDGETS.totalInitialJsGzipBytes)})`,
    );
  }
  if (entryCssGzip > BUDGETS.entryCssGzipBytes) {
    failures.push(
      `Entry CSS gzip (${kb(entryCssGzip)}) exceeds budget (${kb(BUDGETS.entryCssGzipBytes)})`,
    );
  }

  return {
    ok: failures.length === 0,
    rows,
    entryJsGzip,
    totalInitialJsRaw,
    totalInitialJsGzip,
    entryCssGzip,
    failures,
  };
}

function main() {
  const result = checkBundleBudget();
  console.log("=== Frontend Bundle Budget Report ===");
  for (const row of result.rows) {
    console.log(
      `  [${row.kind.padEnd(10)}] ${row.ref.padEnd(42)} raw=${kb(row.rawBytes).padStart(10)}  gzip=${kb(row.gzipBytes).padStart(9)}`,
    );
  }
  console.log("-------------------------------------");
  console.log(
    `  Entry JS gzip:         ${kb(result.entryJsGzip)} / ${kb(BUDGETS.entryJsGzipBytes)}`,
  );
  console.log(
    `  Total Initial JS gzip: ${kb(result.totalInitialJsGzip)} (raw ${kb(result.totalInitialJsRaw)}) / ${kb(BUDGETS.totalInitialJsGzipBytes)}`,
  );
  console.log(
    `  Entry CSS gzip:        ${kb(result.entryCssGzip)} / ${kb(BUDGETS.entryCssGzipBytes)}`,
  );

  if (!result.ok) {
    console.error("\nBundle budget check FAILED:");
    for (const msg of result.failures) {
      console.error(`  - ${msg}`);
    }
    process.exit(1);
  }

  console.log("\nPASS: All bundle size budgets and ONNX lazy-load checks succeeded.");
}

const isDirectEntry =
  process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;
if (isDirectEntry) {
  main();
}
