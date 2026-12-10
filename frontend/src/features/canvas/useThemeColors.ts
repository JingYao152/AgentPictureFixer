import { type ResolvedTheme, useResolvedTheme } from "../../stores/usePreferencesStore";

export interface ThemeColors {
  artboard: string;
  artboardShadow: string;
  selection: string;
  selectionFill: string;
  overlay: string;
  grid: string;
  text: string;
}

export const CANVAS_THEME_COLORS: Record<ResolvedTheme, ThemeColors> = {
  dark: {
    artboard: "#18181B",
    artboardShadow: "rgba(0, 0, 0, 0.7)",
    selection: "#0A84FF",
    selectionFill: "#FFFFFF",
    overlay: "rgba(0, 0, 0, 0.55)",
    grid: "rgba(255, 255, 255, 0.08)",
    text: "#FFFFFF",
  },
  light: {
    artboard: "#E5E5EA",
    artboardShadow: "rgba(0, 0, 0, 0.18)",
    selection: "#0071E3",
    selectionFill: "#FFFFFF",
    overlay: "rgba(0, 0, 0, 0.35)",
    grid: "rgba(0, 0, 0, 0.08)",
    text: "#1C1C1E",
  },
};

export function useThemeColors(): ThemeColors {
  return CANVAS_THEME_COLORS[useResolvedTheme()];
}
