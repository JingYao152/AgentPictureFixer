import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import en from "../locales/en.json";

type Catalogue = { [key: string]: string | Catalogue };

const flatten = (value: Catalogue, prefix = ""): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const [key, child] of Object.entries(value)) {
    const pathPrefix = prefix ? `${prefix}.${key}` : key;
    if (typeof child === "string") {
      out[pathPrefix] = child;
    } else {
      Object.assign(out, flatten(child, pathPrefix));
    }
  }
  return out;
};

const backendCatalogue = readFileSync(
  path.resolve(process.cwd(), "../backend/app/core/errors.py"),
  "utf-8",
);

const backendCodes = [...backendCatalogue.matchAll(/= "([a-z_]+\.[a-z_]+)"/g)].map(
  (match) => match[1],
);

describe("error message catalogue", () => {
  it("covers every backend error code", () => {
    expect(backendCodes.length).toBeGreaterThan(30);
    const translations = flatten(en as Catalogue);

    const missing = backendCodes.filter((code) => translations[`errors.${code}`] === undefined);

    expect(missing).toEqual([]);
  });
});
