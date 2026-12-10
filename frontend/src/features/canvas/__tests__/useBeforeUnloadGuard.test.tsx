import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useBeforeUnloadGuard } from "../useDocumentHistory";

describe("useBeforeUnloadGuard", () => {
  afterEach(() => cleanup());

  it("prompts only while the document has unsaved changes", () => {
    const { rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) => useBeforeUnloadGuard(enabled),
      { initialProps: { enabled: true } },
    );

    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    act(() => {
      window.dispatchEvent(dirtyEvent);
    });
    expect(dirtyEvent.defaultPrevented).toBe(true);

    rerender({ enabled: false });

    const cleanEvent = new Event("beforeunload", { cancelable: true });
    act(() => {
      window.dispatchEvent(cleanEvent);
    });
    expect(cleanEvent.defaultPrevented).toBe(false);
  });
});
