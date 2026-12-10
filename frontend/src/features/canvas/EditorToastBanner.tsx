import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

export type EditorToastTone = "status" | "info" | "error";

export interface EditorToastBannerProps {
  text: string;
  tone: EditorToastTone;
  onDismiss: () => void;
}

const TONE_CLASSES: Record<EditorToastTone, string> = {
  error:
    "border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]",
  info: "border-[var(--color-accent-blue)]/40 bg-[var(--color-glass-elevated)] text-[var(--color-accent-blue)]",
  status:
    "border-[var(--color-border)] bg-[var(--color-glass-elevated)] text-[var(--color-text-primary)]",
};

/** Floating dismissible status/info/error toast rendered in the editor bottom dock. */
export function EditorToastBanner({ text, tone, onDismiss }: Readonly<EditorToastBannerProps>) {
  const { t } = useTranslation();
  const baseClasses = `pointer-events-auto flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs shadow-xl backdrop-blur-2xl ${TONE_CLASSES[tone]}`;

  const content = (
    <>
      <span>{text}</span>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={t("editor.dismissNotice")}
        title={t("editor.dismissNotice")}
        className="rounded-full p-0.5 opacity-75 transition-opacity hover:opacity-100"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </>
  );

  if (tone === "error") {
    return (
      <div role="alert" className={baseClasses}>
        {content}
      </div>
    );
  }

  return <output className={baseClasses}>{content}</output>;
}
