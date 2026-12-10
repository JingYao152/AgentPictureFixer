import { create } from "zustand";
import { persist } from "zustand/middleware";

export type ThemePreference = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";
export type Language = "zh-CN" | "en";

export const DEFAULT_LANGUAGE: Language = "en";

const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Resolves the language from the browser, defaulting to English. */
export const detectBrowserLanguage = (): Language => {
  if (typeof navigator === "undefined") return DEFAULT_LANGUAGE;
  const preferred = navigator.languages?.[0] ?? navigator.language ?? "";
  return preferred.toLowerCase().startsWith("zh") ? "zh-CN" : DEFAULT_LANGUAGE;
};

const readSystemTheme = (): ResolvedTheme => {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "dark";
  }
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
};

export interface PreferencesState {
  theme: ThemePreference;
  systemTheme: ResolvedTheme;
  language: Language;
  setTheme: (theme: ThemePreference) => void;
  setLanguage: (language: Language) => void;
  initSystemTheme: () => () => void;
}

export const usePreferencesStore = create<PreferencesState>()(
  persist(
    (set) => ({
      theme: "system",
      systemTheme: readSystemTheme(),
      language: detectBrowserLanguage(),
      setTheme: (theme) => set({ theme }),
      setLanguage: (language) => set({ language }),
      initSystemTheme: () => {
        if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
          return () => undefined;
        }
        const media = window.matchMedia(DARK_QUERY);
        const sync = (event?: MediaQueryListEvent) => {
          const prefersDark = event?.matches ?? media.matches;
          set({ systemTheme: prefersDark ? "dark" : "light" });
        };
        sync();
        media.addEventListener("change", sync);
        return () => media.removeEventListener("change", sync);
      },
    }),
    {
      name: "studio.preferences",
      partialize: (state) => ({ theme: state.theme, language: state.language }),
    },
  ),
);

export const selectResolvedTheme = (state: PreferencesState): ResolvedTheme =>
  state.theme === "system" ? state.systemTheme : state.theme;

export const useResolvedTheme = (): ResolvedTheme => usePreferencesStore(selectResolvedTheme);
