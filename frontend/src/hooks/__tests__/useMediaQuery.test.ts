import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { installMatchMedia, setViewportWidth } from "../../test/matchMedia";
import { useMediaQuery } from "../useMediaQuery";

describe("useMediaQuery", () => {
  afterEach(() => {
    installMatchMedia();
    setViewportWidth(1280);
  });

  it("falls back to defaultMatches (true) when window.matchMedia is unavailable", () => {
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      writable: true,
      value: undefined,
    });

    const { result: defaultTrue } = renderHook(() => useMediaQuery("(min-width: 900px)"));
    expect(defaultTrue.current).toBe(true);

    const { result: explicitFalse } = renderHook(() => useMediaQuery("(min-width: 900px)", false));
    expect(explicitFalse.current).toBe(false);
  });

  it("evaluates media queries and updates reactively when viewport width changes", () => {
    setViewportWidth(1280);
    const { result } = renderHook(() => useMediaQuery("(min-width: 900px)", true));
    expect(result.current).toBe(true);

    act(() => {
      setViewportWidth(768);
    });
    expect(result.current).toBe(false);

    act(() => {
      setViewportWidth(900);
    });
    expect(result.current).toBe(true);
  });
});
