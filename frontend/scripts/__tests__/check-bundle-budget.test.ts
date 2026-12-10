import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
// @ts-expect-error ESM script module without .d.ts
import { checkBundleBudget } from "../check-bundle-budget.mjs";

const tempDirs: string[] = [];

function createFixtureDist(files: Record<string, string>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "bundle-budget-test-"));
  tempDirs.push(dir);
  for (const [relPath, content] of Object.entries(files)) {
    const abs = path.join(dir, relPath);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe("check-bundle-budget minified ES import detection", () => {
  it("fails on direct minified Rollup named ONNX import", () => {
    const distDir = createFixtureDist({
      "index.html":
        '<html><head><link rel="stylesheet" href="/assets/index.css"><script type="module" src="/assets/index-abc.js"></script></head></html>',
      "assets/index.css": "body{margin:0}",
      "assets/index-abc.js": 'import{r as d,e as f}from"./ort-web.js";console.log(d,f);',
      "assets/ort-web.js": "export const r=1,e=2;",
    });

    const result = checkBundleBudget(distDir);
    expect(result.ok).toBe(false);
    expect(result.failures.some((msg: string) => msg.includes("./ort-web.js"))).toBe(true);
  });

  it("fails on transitive minified Rollup named ONNX import", () => {
    const distDir = createFixtureDist({
      "index.html":
        '<html><head><link rel="stylesheet" href="/assets/index.css"><script type="module" src="/assets/index-abc.js"></script></head></html>',
      "assets/index.css": "body{margin:0}",
      "assets/index-abc.js": 'import{a as b}from"./helper.js";console.log(b);',
      "assets/helper.js": 'import{c}from"./onnxruntime-web.js";export const a=c;',
      "assets/onnxruntime-web.js": "export const c=42;",
    });

    const result = checkBundleBudget(distDir);
    expect(result.ok).toBe(false);
    expect(result.failures.some((msg: string) => msg.includes("./onnxruntime-web.js"))).toBe(true);
  });

  it("allows lazy dynamic import() of ONNX chunks", () => {
    const distDir = createFixtureDist({
      "index.html":
        '<html><head><link rel="stylesheet" href="/assets/index.css"><script type="module" src="/assets/index-abc.js"></script></head></html>',
      "assets/index.css": "body{margin:0}",
      "assets/index-abc.js":
        'import{a}from"./helper.js";export const load=()=>import("./ort-web.js");console.log(a);',
      "assets/helper.js": "export const a=1;",
      "assets/ort-web.js": "export const ort=true;",
    });

    const result = checkBundleBudget(distDir);
    expect(result.ok).toBe(true);
    expect(result.failures).toEqual([]);
  });
});
