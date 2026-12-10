import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { ExportModal } from "../ExportModal";

const mocks = vi.hoisted(() => ({
  listExportPresets: vi.fn(async () => ({
    data: {
      presets: [
        {
          id: "amazon_main",
          platform: "amazon",
          name_en: "Amazon Main Image",
          name_zh: "Amazon 主图",
          description_en: "2000x2000 JPEG on pure white #FFFFFF",
          description_zh: "2000x2000 纯白底 JPEG",
          width: 2000,
          height: 2000,
          format: "jpeg",
          quality: 92,
          fit_mode: "contain",
          background_color: "#FFFFFF",
        },
      ],
    },
  })),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  listExportPresetsApiExportPresetsGet: mocks.listExportPresets,
}));

describe("ExportModal export lifecycle", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows a busy state and closes only after a successful export", async () => {
    let resolveExport: () => void = () => {};
    const pending = new Promise<void>((resolve) => {
      resolveExport = resolve;
    });
    const onExportSingle = vi.fn(() => pending);
    const onClose = vi.fn();

    render(<ExportModal isOpen onClose={onClose} onExportSingle={onExportSingle} />);
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadMaster"),
      }),
    );

    expect(onExportSingle).toHaveBeenCalledWith({
      format: "png",
      scale: 1,
      quality: 90,
      presetId: undefined,
      aiUpscale: "none",
    });
    expect(screen.getByText(i18n.t("exportModal.exporting"))).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();

    resolveExport();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("exports a layered PSD when selected", async () => {
    const onExportSingle = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();

    render(<ExportModal isOpen onClose={onClose} onExportSingle={onExportSingle} />);
    fireEvent.click(screen.getByRole("button", { name: /psd/i }));
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadMaster"),
      }),
    );

    await waitFor(() =>
      expect(onExportSingle).toHaveBeenCalledWith({
        format: "psd",
        scale: 1,
        quality: 90,
        presetId: undefined,
        aiUpscale: "none",
      }),
    );
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("applies commercial platform preset and AI upscale selection", async () => {
    const onExportSingle = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();

    render(<ExportModal isOpen onClose={onClose} onExportSingle={onExportSingle} />);

    const select = await screen.findByTestId("export-preset-select");
    await waitFor(() => expect(select.querySelectorAll("option").length).toBeGreaterThan(1));

    fireEvent.change(select, { target: { value: "amazon_main" } });
    fireEvent.click(screen.getByTestId("export-upscale-2x"));
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadMaster"),
      }),
    );

    await waitFor(() =>
      expect(onExportSingle).toHaveBeenCalledWith({
        format: "jpeg",
        scale: 1,
        quality: 92,
        presetId: "amazon_main",
        aiUpscale: "2x",
      }),
    );
  });

  it("reports a partial batch failure and keeps the modal open", async () => {
    const onExportBatchZip = vi.fn().mockResolvedValue(2);
    const onClose = vi.fn();

    render(
      <ExportModal
        isOpen
        candidateCount={4}
        onClose={onClose}
        onExportSingle={vi.fn()}
        onExportBatchZip={onExportBatchZip}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadAllCandidates"),
      }),
    );

    expect(
      await screen.findByText(i18n.t("exportModal.partialFailure", { count: 2 })),
    ).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("closes a successful batch with no failures and shows no notice", async () => {
    const onExportBatchZip = vi.fn().mockResolvedValue(0);
    const onClose = vi.fn();

    render(
      <ExportModal
        isOpen
        candidateCount={4}
        onClose={onClose}
        onExportSingle={vi.fn()}
        onExportBatchZip={onExportBatchZip}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadAllCandidates"),
      }),
    );

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(i18n.t("exportModal.partialFailure", { count: 1 }))).toBeNull();
  });

  it("stays open and reports a failure", async () => {
    const onExportSingle = vi.fn().mockRejectedValue({
      error_code: "export.render_failed",
      detail: "render failed",
    });
    const onClose = vi.fn();

    render(<ExportModal isOpen onClose={onClose} onExportSingle={onExportSingle} />);
    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("exportModal.downloadMaster"),
      }),
    );

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByRole("alert").textContent).toContain(i18n.t("errors.export.render_failed"));
    expect(onClose).not.toHaveBeenCalled();
  });
});
