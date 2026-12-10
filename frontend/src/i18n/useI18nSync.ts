import { useEffect } from "react";
import { usePreferencesStore } from "../stores/usePreferencesStore";
import i18n from "./index";

/** Applies the stored language to i18next and the document element. */
export function useI18nSync(): void {
  const language = usePreferencesStore((state) => state.language);

  useEffect(() => {
    void i18n.changeLanguage(language);
    document.documentElement.lang = language;
  }, [language]);
}
