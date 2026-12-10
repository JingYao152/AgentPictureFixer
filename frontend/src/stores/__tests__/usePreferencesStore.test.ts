import { beforeEach, describe, expect, it, vi } from "vitest";
import { setSystemPrefersDark } from "../../test/matchMedia";
import {
  detectBrowserLanguage,
  selectResolvedTheme,
  usePreferencesStore,
} from "../usePreferencesStore";

const setBrowserLanguages = (languages: string[]) => {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages);
};

describe("usePreferencesStore", () => {
  beforeEach(() => {
    localStorage.clear();
    usePreferencesStore.setState({ theme: "system" });
  });

  it("defaults to the system preference", () => {
    expect(usePreferencesStore.getState().theme).toBe("system");
  });

  it("persists an explicit theme", () => {
    usePreferencesStore.getState().setTheme("light");

    const stored = JSON.parse(localStorage.getItem("studio.preferences") ?? "{}");
    expect(stored.state.theme).toBe("light");
  });

  it("resolves system appearance and follows live changes", () => {
    const unsubscribe = usePreferencesStore.getState().initSystemTheme();

    setSystemPrefersDark(false);
    expect(selectResolvedTheme(usePreferencesStore.getState())).toBe("light");

    setSystemPrefersDark(true);
    expect(selectResolvedTheme(usePreferencesStore.getState())).toBe("dark");

    unsubscribe();
  });

  it("lets an explicit theme override the system appearance", () => {
    setSystemPrefersDark(false);
    usePreferencesStore.getState().setTheme("dark");

    expect(selectResolvedTheme(usePreferencesStore.getState())).toBe("dark");
  });

  it("detects Simplified Chinese from a Chinese browser", () => {
    setBrowserLanguages(["zh-TW", "en-US"]);
    expect(detectBrowserLanguage()).toBe("zh-CN");
  });

  it("defaults a non-Chinese browser to English", () => {
    setBrowserLanguages(["fr-FR"]);
    expect(detectBrowserLanguage()).toBe("en");
  });

  it("persists an explicit language choice", () => {
    usePreferencesStore.getState().setLanguage("zh-CN");

    const stored = JSON.parse(localStorage.getItem("studio.preferences") ?? "{}");
    expect(stored.state.language).toBe("zh-CN");
  });
});
