import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { createElement } from "react";
import { describe, expect, it, vi } from "vitest";
import type { LayerDocument } from "../../../../api/generated/types.gen";
import { useEditorDocumentActions } from "../useEditorDocumentActions";

const mocks = vi.hoisted(() => ({
  uploadAsset: vi.fn(async () => ({
    data: { id: "asset-new", width: 512, height: 512 },
  })),
  updateSession: vi.fn(async () => ({ data: { id: "sess-1", title: "Renamed" } })),
  selectCandidate: vi.fn(async () => ({
    data: {
      id: "sess-1",
      document: {
        schema_version: "1.0",
        canvas_width: 512,
        canvas_height: 512,
        active_layer_id: "l2",
        layers: [],
      },
    },
  })),
}));

vi.mock("../../../../api/generated/sdk.gen", () => ({
  uploadAssetApiAssetsUploadPost: mocks.uploadAsset,
  updateSessionApiSessionsSessionIdPatch: mocks.updateSession,
  selectCandidateApiSessionsSessionIdSelectCandidatePost: mocks.selectCandidate,
}));

const DOC: LayerDocument = {
  schema_version: "1.0",
  canvas_width: 1080,
  canvas_height: 1080,
  active_layer_id: "l1",
  layers: [],
};

function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
}

describe("useEditorDocumentActions", () => {
  it("validates MIME/size on image import and adds raster layer on valid upload", async () => {
    const showNotice = vi.fn();
    const addRasterLayer = vi.fn(() => "layer-new");
    const history = {
      pushDocument: vi.fn(),
      previewColor: vi.fn(),
      commitPreview: vi.fn(),
      resetColor: vi.fn(),
      updateLayerTransform: vi.fn(),
      setLayerOpacity: vi.fn(),
      toggleLayerVisibility: vi.fn(),
      setLayerLocked: vi.fn(),
      setLayerBlendMode: vi.fn(),
      setLayerMask: vi.fn(),
      addRasterLayer,
      updateTextLayer: vi.fn(),
    };

    const { result } = renderHook(
      () =>
        useEditorDocumentActions({
          sessionId: "sess-1",
          doc: DOC,
          activeLayer: null,
          candidateAssetIds: ["cand-1"],
          isEditingPaused: false,
          isTextEditing: false,
          hasRevisionConflict: false,
          history,
          startCreatingText: vi.fn(),
          showNotice,
        }),
      { wrapper: makeWrapper() },
    );

    expect(result.current.candidateList).toHaveLength(1);

    const badFile = new File(["hello"], "doc.txt", { type: "text/plain" });
    await act(async () => {
      await result.current.handleImportImageLayer(badFile, "picker");
    });
    expect(showNotice).toHaveBeenCalledWith(expect.any(String), "error");
    expect(mocks.uploadAsset).not.toHaveBeenCalled();

    const goodFile = new File(["png"], "photo.png", { type: "image/png" });
    await act(async () => {
      await result.current.handleImportImageLayer(goodFile, "paste");
    });
    expect(mocks.uploadAsset).toHaveBeenCalledTimes(1);
    expect(addRasterLayer).toHaveBeenCalledWith({
      assetId: "asset-new",
      name: "photo.png",
      assetWidth: 512,
      assetHeight: 512,
    });
  });

  it("forwards preset_id and ai_upscale in handleExportSingle", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([105, 109, 103]), {
        status: 200,
        headers: { "Content-Type": "image/jpeg" },
      }),
    );
    const createUrlSpy = vi
      .spyOn(window.URL, "createObjectURL")
      .mockReturnValue("blob:mock-export");
    const revokeUrlSpy = vi.spyOn(window.URL, "revokeObjectURL").mockImplementation(() => {});
    const history = {
      pushDocument: vi.fn(),
      previewColor: vi.fn(),
      commitPreview: vi.fn(),
      resetColor: vi.fn(),
      updateLayerTransform: vi.fn(),
      setLayerOpacity: vi.fn(),
      toggleLayerVisibility: vi.fn(),
      setLayerLocked: vi.fn(),
      setLayerBlendMode: vi.fn(),
      setLayerMask: vi.fn(),
      addRasterLayer: vi.fn(() => "l-new"),
      updateTextLayer: vi.fn(),
    };

    const { result } = renderHook(
      () =>
        useEditorDocumentActions({
          sessionId: "sess-export",
          doc: DOC,
          activeLayer: null,
          candidateAssetIds: [],
          isEditingPaused: false,
          isTextEditing: false,
          hasRevisionConflict: false,
          history,
          startCreatingText: vi.fn(),
          showNotice: vi.fn(),
        }),
      { wrapper: makeWrapper() },
    );

    await act(async () => {
      await result.current.handleExportSingle({
        format: "jpeg",
        scale: 1,
        quality: 92,
        presetId: "amazon_main",
        aiUpscale: "2x",
      });
    });

    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/sessions/sess-export/export",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          format: "jpeg",
          scale: 1,
          quality: 92,
          ai_upscale: "2x",
          preset_id: "amazon_main",
        }),
      }),
    );

    fetchSpy.mockRestore();
    createUrlSpy.mockRestore();
    revokeUrlSpy.mockRestore();
  });

  it("routes continuous opacity and rotation edits through preview and commitPreview", () => {
    const previewLayerOpacity = vi.fn();
    const previewLayerTransform = vi.fn();
    const commitPreview = vi.fn();
    const setLayerOpacity = vi.fn();
    const updateLayerTransform = vi.fn();
    const history = {
      pushDocument: vi.fn(),
      previewColor: vi.fn(),
      previewLayerOpacity,
      previewLayerTransform,
      commitPreview,
      resetColor: vi.fn(),
      updateLayerTransform,
      setLayerOpacity,
      toggleLayerVisibility: vi.fn(),
      setLayerLocked: vi.fn(),
      setLayerBlendMode: vi.fn(),
      setLayerMask: vi.fn(),
      addRasterLayer: vi.fn(() => "l-new"),
      updateTextLayer: vi.fn(),
    };

    const { result } = renderHook(
      () =>
        useEditorDocumentActions({
          sessionId: "sess-preview",
          doc: DOC,
          activeLayer: null,
          candidateAssetIds: [],
          isEditingPaused: false,
          isTextEditing: false,
          hasRevisionConflict: false,
          history,
          startCreatingText: vi.fn(),
          showNotice: vi.fn(),
        }),
      { wrapper: makeWrapper() },
    );

    act(() => {
      result.current.handlePreviewLayerOpacity("l1", 0.4);
      result.current.handlePreviewLayerOpacity("l1", 0.6);
      result.current.handlePreviewLayerTransform("l1", { rotation: 45 });
    });

    expect(previewLayerOpacity).toHaveBeenCalledTimes(2);
    expect(previewLayerTransform).toHaveBeenCalledWith("l1", { rotation: 45 });
    expect(setLayerOpacity).not.toHaveBeenCalled();
    expect(updateLayerTransform).not.toHaveBeenCalled();

    act(() => {
      result.current.handleCommitLayerPreview();
    });
    expect(commitPreview).toHaveBeenCalledTimes(1);
  });
});
