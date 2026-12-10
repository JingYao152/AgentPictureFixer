import type { ParseKeys } from "i18next";
import { Monitor, Moon, Sun } from "lucide-react";
import { useTranslation } from "react-i18next";
import { type ThemePreference, usePreferencesStore } from "../../stores/usePreferencesStore";

const OPTIONS: {
  value: ThemePreference;
  labelKey: ParseKeys;
  icon: typeof Sun;
}[] = [
  { value: "system", labelKey: "themeToggle.system", icon: Monitor },
  { value: "light", labelKey: "themeToggle.light", icon: Sun },
  { value: "dark", labelKey: "themeToggle.dark", icon: Moon },
];

export interface ThemeToggleProps {
  className?: string;
}

export function ThemeToggle({ className = "" }: ThemeToggleProps) {
  const { t } = useTranslation();
  const theme = usePreferencesStore((state) => state.theme);
  const setTheme = usePreferencesStore((state) => state.setTheme);

  return (
    <fieldset
      aria-label={t("themeToggle.appearance")}
      className={`flex items-center gap-0.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 ${className}`}
    >
      {OPTIONS.map((option) => {
        const Icon = option.icon;
        const isActive = theme === option.value;

        return (
          <button
            key={option.value}
            type="button"
            aria-label={t("themeToggle.optionLabel", { option: t(option.labelKey) })}
            aria-pressed={isActive}
            title={t("themeToggle.optionLabel", { option: t(option.labelKey) })}
            onClick={() => setTheme(option.value)}
            className={`rounded-[7px] p-1.5 transition-colors ${
              isActive
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
          </button>
        );
      })}
    </fieldset>
  );
}

export default ThemeToggle;
