import { describe, expect, it } from "vitest";
import en from "../locales/en.json";
import zhCN from "../locales/zh-CN.json";

type Catalogue = { [key: string]: string | Catalogue };

const flatten = (value: Catalogue, prefix = ""): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const [key, child] of Object.entries(value)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof child === "string") {
      out[path] = child;
    } else {
      Object.assign(out, flatten(child, path));
    }
  }
  return out;
};

const enKeys = flatten(en as Catalogue);
const zhKeys = flatten(zhCN as Catalogue);

describe("translation catalogues", () => {
  it("exposes the same keys in both locales", () => {
    expect(Object.keys(zhKeys).sort()).toEqual(Object.keys(enKeys).sort());
  });

  it("has no empty translations", () => {
    for (const [key, value] of Object.entries(enKeys)) {
      expect(value.trim(), `en.${key}`).not.toBe("");
    }
    for (const [key, value] of Object.entries(zhKeys)) {
      expect(value.trim(), `zh-CN.${key}`).not.toBe("");
    }
  });

  it("keeps interpolation placeholders aligned", () => {
    const placeholders = (value: string) => (value.match(/\{\{\s*[\w.]+\s*\}\}/g) ?? []).sort();

    for (const key of Object.keys(enKeys)) {
      expect(placeholders(zhKeys[key] ?? ""), key).toEqual(placeholders(enKeys[key]));
    }
  });
});
