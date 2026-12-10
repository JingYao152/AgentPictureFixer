import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { usePreferencesStore } from "../../../stores/usePreferencesStore";
import { useThemeColors } from "../useThemeColors";

describe("useThemeColors", () => {
  beforeEach(() => {
    localStorage.clear();
    usePreferencesStore.setState({ theme: "dark" });
  });

  it("resolves the dark artboard", () => {
    const { result } = renderHook(() => useThemeColors());

    expect(result.current.artboard).toBe("#18181B");
  });

  it("switches to the light artboard", () => {
    const { result } = renderHook(() => useThemeColors());

    act(() => usePreferencesStore.getState().setTheme("light"));

    expect(result.current.artboard).toBe("#E5E5EA");
  });
});
