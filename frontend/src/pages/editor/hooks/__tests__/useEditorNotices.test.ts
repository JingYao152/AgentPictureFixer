import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEditorNotices } from "../useEditorNotices";

describe("useEditorNotices", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("auto-dismisses status and info notices after 4.5s, but keeps error notices", () => {
    vi.useFakeTimers();
    const addRasterLayer = vi.fn(() => "layer-1");
    const { result } = renderHook(() => useEditorNotices({ addRasterLayer }));

    act(() => {
      result.current.showNotice("Saved", "status");
    });
    expect(result.current.notice?.text).toBe("Saved");
    expect(result.current.notice?.tone).toBe("status");

    act(() => {
      vi.advanceTimersByTime(4500);
    });
    expect(result.current.notice).toBeNull();

    act(() => {
      result.current.showNotice("Tip", "info");
    });
    expect(result.current.notice?.tone).toBe("info");
    act(() => {
      vi.advanceTimersByTime(4500);
    });
    expect(result.current.notice).toBeNull();

    act(() => {
      result.current.showNotice("Boom", "error");
    });
    act(() => {
      vi.advanceTimersByTime(10_000);
    });
    expect(result.current.notice?.text).toBe("Boom");

    act(() => {
      result.current.dismissNotice();
    });
    expect(result.current.notice).toBeNull();
  });

  it("mounts recovered assets as raster layers and clears recoverableAssetIds", () => {
    const addRasterLayer = vi.fn(() => "layer-rec");
    const { result } = renderHook(() => useEditorNotices({ addRasterLayer }));

    act(() => {
      result.current.setRecoverableAssetIds(["asset-a", "asset-b"]);
    });
    expect(result.current.recoverableAssetIds).toEqual(["asset-a", "asset-b"]);

    act(() => {
      result.current.handleMountRecoveredAssets();
    });

    expect(addRasterLayer).toHaveBeenCalledTimes(2);
    expect(addRasterLayer).toHaveBeenNthCalledWith(1, {
      assetId: "asset-a",
      name: expect.any(String),
    });
    expect(addRasterLayer).toHaveBeenNthCalledWith(2, {
      assetId: "asset-b",
      name: expect.any(String),
    });
    expect(result.current.recoverableAssetIds).toEqual([]);
    expect(result.current.notice?.tone).toBe("status");
  });
});
