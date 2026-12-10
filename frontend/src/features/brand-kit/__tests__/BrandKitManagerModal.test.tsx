import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { BrandKitManagerModal } from "../BrandKitManagerModal";

const mocks = vi.hoisted(() => ({
  listBrandKits: vi.fn(async () => ({
    data: [
      {
        id: "kit-1",
        name: "Nordic Studio",
        description: "Daylight",
        logo_asset_id: null,
        palette: ["#D9232E", "#111827"],
        primary_font: "Noto Sans SC",
        style_prompt: "minimalist warm studio",
        reference_asset_ids: [],
        created_at: "2026-11-30T00:00:00Z",
        updated_at: "2026-11-30T00:00:00Z",
      },
    ],
  })),
  createBrandKit: vi.fn(async () => ({
    data: {
      id: "kit-2",
      name: "Urban Brand",
      description: "",
      logo_asset_id: null,
      palette: ["#111827", "#2563EB"],
      primary_font: "Inter",
      style_prompt: "editorial neon",
      reference_asset_ids: [],
      created_at: "2026-11-30T00:00:00Z",
      updated_at: "2026-11-30T00:00:00Z",
    },
  })),
  updateBrandKit: vi.fn(async () => ({ data: {} })),
  deleteBrandKit: vi.fn(async () => ({ data: undefined })),
  uploadAsset: vi.fn(async () => ({ data: { id: "asset-logo" } })),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  listBrandKitsApiBrandKitsGet: mocks.listBrandKits,
  createBrandKitApiBrandKitsPost: mocks.createBrandKit,
  updateBrandKitApiBrandKitsBrandKitIdPatch: mocks.updateBrandKit,
  deleteBrandKitApiBrandKitsBrandKitIdDelete: mocks.deleteBrandKit,
  uploadAssetApiAssetsUploadPost: mocks.uploadAsset,
}));

function renderModal(onClose = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidateSpy = vi.spyOn(client, "invalidateQueries");
  const view = render(
    <QueryClientProvider client={client}>
      <BrandKitManagerModal isOpen onClose={onClose} />
    </QueryClientProvider>,
  );
  return { ...view, onClose, invalidateSpy };
}

describe("BrandKitManagerModal", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders inside a native <dialog>, creates a Brand Kit, and invalidates ['brand-kits']", async () => {
    const { container, invalidateSpy } = renderModal();
    const dialog = container.querySelector("dialog");
    expect(dialog).not.toBeNull();

    expect(await screen.findByText("Nordic Studio")).toBeTruthy();

    fireEvent.change(screen.getByLabelText(i18n.t("brandKit.nameLabel")), {
      target: { value: "Urban Brand" },
    });
    fireEvent.change(screen.getByLabelText(i18n.t("brandKit.stylePromptLabel")), {
      target: { value: "editorial neon" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("brandKit.save") }));

    await waitFor(() => expect(mocks.createBrandKit).toHaveBeenCalledTimes(1));
    expect(mocks.createBrandKit).toHaveBeenCalledWith({
      body: expect.objectContaining({
        name: "Urban Brand",
        style_prompt: "editorial neon",
      }),
    });
    await waitFor(() => expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["brand-kits"] }));
  });

  it("dismisses cleanly when Escape is pressed", async () => {
    const onClose = vi.fn();
    renderModal(onClose);
    expect(await screen.findByText("Nordic Studio")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
