import { useEffect } from "react";
import { usePreferencesStore, useResolvedTheme } from "../../stores/usePreferencesStore";

export function useThemeSync(): void {
  const resolvedTheme = useResolvedTheme();

  useEffect(() => usePreferencesStore.getState().initSystemTheme(), []);

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = resolvedTheme;
    root.style.colorScheme = resolvedTheme;
  }, [resolvedTheme]);
}
