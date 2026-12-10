import { useQueryClient } from "@tanstack/react-query";
import { Loader2, Sparkles, Type, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { applyMarketingTemplateApiMarketingTemplatesTemplateIdApplyPost } from "../../api/generated/sdk.gen";
import type {
  ApplyMarketingTemplateResponse,
  MarketingTemplate,
} from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

interface MarketingTemplateModalProps {
  template: MarketingTemplate;
  onClose: () => void;
}

export function MarketingTemplateModal({ template, onClose }: MarketingTemplateModalProps) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const isZh = i18n.language.toLowerCase().startsWith("zh");
  const defaultSubject = isZh ? template.default_subject_zh : template.default_subject_en;
  const displayName = isZh ? template.name_zh : template.name_en;
  const displayDescription = isZh ? template.description_zh : template.description_en;

  const [subjectPrompt, setSubjectPrompt] = useState(defaultSubject);
  const [candidateCount, setCandidateCount] = useState(2);
  const [includeTextOverlay, setIncludeTextOverlay] = useState(
    (template.default_text_layers?.length ?? 0) > 0,
  );
  const [isLaunching, setIsLaunching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isLaunching) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isLaunching, onClose]);

  const handleLaunch = async () => {
    if (isLaunching) return;
    setIsLaunching(true);
    setError(null);
    try {
      const res = await applyMarketingTemplateApiMarketingTemplatesTemplateIdApplyPost({
        path: { template_id: template.id },
        body: {
          subject_prompt: subjectPrompt.trim() || defaultSubject,
          candidate_count: candidateCount,
          include_text_overlay: includeTextOverlay,
          locale: isZh ? "zh" : "en",
        },
      });
      const data = res.data as ApplyMarketingTemplateResponse | undefined;
      if (res.error || !data?.session_id) {
        throw res.error ?? new Error(t("marketingTemplates.launchFailed"));
      }
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      onClose();
      navigate(`/editor/${data.session_id}`);
    } catch (err: unknown) {
      setError(resolveErrorMessage(err, "marketingTemplates.launchFailed"));
      setIsLaunching(false);
    }
  };

  const hasTextLayers = (template.default_text_layers?.length ?? 0) > 0;

  return (
    <dialog
      open
      aria-modal="true"
      aria-labelledby="marketing-template-modal-title"
      className="fixed inset-0 z-50 m-0 flex h-full max-h-none w-full max-w-none items-center justify-center border-0 bg-[var(--color-backdrop)] p-4 backdrop-blur-md"
    >
      <div className="w-full max-w-lg overflow-hidden rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] shadow-2xl backdrop-blur-2xl">
        {/* Visual Header Banner */}
        <div
          className="relative flex items-end justify-between px-6 py-5"
          style={{ background: template.accent_gradient }}
        >
          <div>
            <div className="mb-1 flex items-center gap-2">
              <span className="rounded-md bg-[var(--color-backdrop)] px-2 py-0.5 text-[11px] font-semibold text-[var(--color-text-on-accent)] backdrop-blur-md">
                {template.aspect_ratio} · {template.canvas_width}×{template.canvas_height}
              </span>
              <span className="rounded-md bg-[var(--color-surface-active)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-text-on-accent)] backdrop-blur-md">
                {t(`marketingTemplates.categories.${template.category}`)}
              </span>
            </div>
            <h3
              id="marketing-template-modal-title"
              className="text-lg font-semibold tracking-tight text-[var(--color-text-on-accent)]"
            >
              {displayName}
            </h3>
          </div>
          <button
            type="button"
            disabled={isLaunching}
            onClick={onClose}
            aria-label={t("marketingTemplates.cancel")}
            className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)] transition-colors hover:brightness-110 disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form Body */}
        <div className="space-y-5 p-6">
          <p className="text-xs leading-relaxed text-[var(--color-text-secondary)]">
            {displayDescription}
          </p>

          <div>
            <label
              htmlFor="template-subject-input"
              className="mb-1.5 block text-xs font-medium text-[var(--color-text-primary)]"
            >
              {t("marketingTemplates.subjectLabel")}
            </label>
            <textarea
              id="template-subject-input"
              rows={3}
              value={subjectPrompt}
              onChange={(e) => setSubjectPrompt(e.target.value)}
              placeholder={t("marketingTemplates.subjectPlaceholder")}
              className="w-full resize-none rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] focus:border-[var(--color-accent-blue)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-[var(--color-text-secondary)]">
                {t("marketingTemplates.candidatesLabel")}
              </span>
              <div className="flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 text-xs">
                {[1, 2, 4].map((count) => (
                  <button
                    key={count}
                    type="button"
                    onClick={() => setCandidateCount(count)}
                    className={`rounded-md px-2.5 py-1 transition-all ${
                      candidateCount === count
                        ? "bg-[var(--color-surface-active)] font-medium text-[var(--color-text-primary)] shadow-sm"
                        : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
                    }`}
                  >
                    {count}
                  </button>
                ))}
              </div>
            </div>

            {hasTextLayers && (
              <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--color-text-primary)]">
                <input
                  type="checkbox"
                  checked={includeTextOverlay}
                  onChange={(e) => setIncludeTextOverlay(e.target.checked)}
                  className="h-4 w-4 rounded border-[var(--color-border)] accent-[var(--color-accent-blue)]"
                />
                <Type className="h-3.5 w-3.5 text-[var(--color-text-secondary)]" />
                <span>{t("marketingTemplates.includeTextOverlay")}</span>
              </label>
            )}
          </div>

          {error && (
            <div role="alert" className="text-xs font-medium text-[var(--color-danger-text)]">
              {error}
            </div>
          )}

          <div className="flex items-center justify-between gap-3 border-t border-[var(--color-border)] pt-4">
            <button
              type="button"
              disabled={isLaunching}
              onClick={() => {
                onClose();
                navigate(`/batch?templateId=${encodeURIComponent(template.id)}`);
              }}
              className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 py-2 text-xs font-semibold text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
            >
              {t("marketingTemplates.runInBatch")}
            </button>
            <div className="flex items-center gap-3">
              <button
                type="button"
                disabled={isLaunching}
                onClick={onClose}
                className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-2 text-xs font-semibold text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
              >
                {t("marketingTemplates.cancel")}
              </button>
              <button
                type="button"
                disabled={isLaunching}
                onClick={() => void handleLaunch()}
                className="flex items-center gap-2 rounded-xl bg-[var(--color-accent-blue)] px-5 py-2 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
              >
                {isLaunching ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>{t("marketingTemplates.launching")}</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="h-3.5 w-3.5" />
                    <span>{t("marketingTemplates.launchNow")}</span>
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </div>
    </dialog>
  );
}
