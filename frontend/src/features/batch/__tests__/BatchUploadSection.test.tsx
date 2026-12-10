import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { BatchUploadSection, type BatchUploadedItem } from "../BatchUploadSection";

const SAMPLE_ITEMS: BatchUploadedItem[] = [
  { assetId: "asset-1", filename: "cat.png", previewUrl: "blob:cat" },
  { assetId: "asset-2", filename: "shoe.jpg", previewUrl: "blob:shoe" },
];

describe("BatchUploadSection", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("renders localized remove labels, semantic tokens, and focus-visible visibility", async () => {
    const onRemoveItem = vi.fn();
    const onClearAll = vi.fn();

    const { rerender } = render(
      <BatchUploadSection
        items={SAMPLE_ITEMS}
        isUploading={false}
        uploadError="File too large"
        fileInputRef={createRef<HTMLInputElement>()}
        onFilesSelected={vi.fn()}
        onRemoveItem={onRemoveItem}
        onClearAll={onClearAll}
      />,
    );

    expect(screen.getByRole("alert").textContent).toBe("File too large");

    const removeCatBtn = screen.getByRole("button", { name: "Remove cat.png" });
    expect(removeCatBtn.className).toContain("bg-[var(--color-backdrop)]");
    expect(removeCatBtn.className).toContain("text-[var(--color-text-on-accent)]");
    expect(removeCatBtn.className).toContain("focus-visible:opacity-100");
    expect(removeCatBtn.className).not.toContain("bg-black/60");

    fireEvent.click(removeCatBtn);
    expect(onRemoveItem).toHaveBeenCalledWith("asset-1");

    fireEvent.click(screen.getByRole("button", { name: i18n.t("batch.clearAll") }));
    expect(onClearAll).toHaveBeenCalledTimes(1);

    await i18n.changeLanguage("zh-CN");
    rerender(
      <BatchUploadSection
        items={SAMPLE_ITEMS}
        isUploading={false}
        uploadError={null}
        fileInputRef={createRef<HTMLInputElement>()}
        onFilesSelected={vi.fn()}
        onRemoveItem={onRemoveItem}
        onClearAll={onClearAll}
      />,
    );

    expect(screen.getByRole("button", { name: "移除 cat.png" })).toBeTruthy();
  });
});
