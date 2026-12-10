import { useTranslation } from "react-i18next";
import { type Language, usePreferencesStore } from "../../stores/usePreferencesStore";

const OPTIONS: { value: Language; label: string }[] = [
  { value: "en", label: "English" },
  { value: "zh-CN", label: "中文" },
];

export interface LanguageToggleProps {
  className?: string;
}

export function LanguageToggle({ className = "" }: LanguageToggleProps) {
  const { t } = useTranslation();
  const language = usePreferencesStore((state) => state.language);
  const setLanguage = usePreferencesStore((state) => state.setLanguage);

  return (
    <fieldset
      aria-label={t("languageToggle.label")}
      className={`flex items-center gap-0.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 ${className}`}
    >
      {OPTIONS.map((option) => {
        const isActive = language === option.value;

        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={isActive}
            title={option.label}
            onClick={() => setLanguage(option.value)}
            className={`rounded-[7px] px-2.5 py-1 text-xs font-medium transition-colors ${
              isActive
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
            }`}
          >
            {option.label}
          </button>
        );
      })}
    </fieldset>
  );
}

export default LanguageToggle;
