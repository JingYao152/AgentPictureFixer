import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { usePreferencesStore } from "../stores/usePreferencesStore";
import en from "./locales/en.json";
import zhCN from "./locales/zh-CN.json";

void i18n.use(initReactI18next).init({
  resources: {
    en: { translation: en },
    "zh-CN": { translation: zhCN },
  },
  lng: usePreferencesStore.getState().language,
  fallbackLng: "en",
  initAsync: false,
  interpolation: { escapeValue: false },
  returnNull: false,
});

export default i18n;
