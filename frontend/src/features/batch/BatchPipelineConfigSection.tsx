import { Loader2, Palette, Play, Plus, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import type {
  BatchStepSpec,
  BrandKitResponse,
  MarketingTemplate,
} from "../../api/generated/types.gen";

export type BatchStepType = BatchStepSpec["step_type"];
export type BatchEditableStepType = Exclude<BatchStepType, "adjust_color">;
export type BatchAspectRatio = NonNullable<BatchStepSpec["aspect_ratio"]>;

export const MAX_PIPELINE_STEPS = 5;

export const AVAILABLE_STEP_TYPES: readonly BatchEditableStepType[] = [
  "remove_background",
  "replace_background",
  "apply_style_preset",
  "resize_aspect",
  "upscale",
];

export const ASPECT_RATIOS: readonly BatchAspectRatio[] = ["1:1", "4:5", "9:16", "16:9", "4:3"];

export const PRESET_OPTIONS = [
  { id: "japanese-fresh", labelEn: "Japanese Fresh", labelZh: "日系清新" },
  { id: "cinematic", labelEn: "Cinematic", labelZh: "电影感" },
  { id: "retro-film", labelEn: "Retro Film", labelZh: "复古胶片" },
] as const;

export interface BatchEditableStep {
  key: string;
  step_type: BatchEditableStepType;
  prompt: string;
  preset_id: string;
  aspect_ratio: BatchAspectRatio;
  scale: number;
}

export interface BatchPipelineConfigSectionProps {
  isZh: boolean;
  marketingTemplates: readonly MarketingTemplate[];
  selectedTemplateId: string;
  brandKits?: readonly BrandKitResponse[];
  selectedBrandKitId?: string;
  applyBrandLogo?: boolean;
  jobTitle: string;
  steps: readonly BatchEditableStep[];
  submitError: string | null;
  canStart: boolean;
  isSubmitting: boolean;
  onSelectTemplate: (template: MarketingTemplate | null) => void;
  onSelectBrandKit?: (brandKitId: string) => void;
  onToggleApplyBrandLogo?: (apply: boolean) => void;
  onOpenBrandKitManager?: () => void;
  onJobTitleChange: (title: string) => void;
  onAddStep: (stepType: BatchEditableStepType) => void;
  onRemoveStep: (key: string) => void;
  onUpdateStep: (key: string, patch: Partial<BatchEditableStep>) => void;
  onStartBatch: () => void;
}

/** Pipeline step builder, marketing template preset selector, and start action for Batch Studio. */
export function BatchPipelineConfigSection({
  isZh,
  marketingTemplates,
  selectedTemplateId,
  brandKits = [],
  selectedBrandKitId = "",
  applyBrandLogo = false,
  jobTitle,
  steps,
  submitError,
  canStart,
  isSubmitting,
  onSelectTemplate,
  onSelectBrandKit,
  onToggleApplyBrandLogo,
  onOpenBrandKitManager,
  onJobTitleChange,
  onAddStep,
  onRemoveStep,
  onUpdateStep,
  onStartBatch,
}: Readonly<BatchPipelineConfigSectionProps>) {
  const { t } = useTranslation();

  return (
    <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-sm font-semibold">{t("batch.pipelineTitle")}</h2>
        <span className="text-xs text-[var(--color-text-tertiary)]">
          {steps.length} / {MAX_PIPELINE_STEPS}
        </span>
      </div>

      {marketingTemplates.length > 0 && (
        <div className="mb-3">
          <label
            htmlFor="batch-template-select"
            className="mb-1 block text-[11px] font-medium text-[var(--color-text-secondary)]"
          >
            {t("batch.templatePresetLabel")}
          </label>
          <select
            id="batch-template-select"
            data-testid="batch-template-select"
            value={selectedTemplateId}
            onChange={(e) => {
              const chosen = marketingTemplates.find((tpl) => tpl.id === e.target.value) ?? null;
              onSelectTemplate(chosen);
            }}
            className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
          >
            <option value="">{t("batch.templatePresetPlaceholder")}</option>
            {marketingTemplates.map((tpl) => (
              <option key={tpl.id} value={tpl.id}>
                {`${isZh ? tpl.name_zh : tpl.name_en} (${tpl.aspect_ratio})`}
              </option>
            ))}
          </select>
        </div>
      )}

      {onSelectBrandKit && (
        <div className="mb-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)]/60 p-3">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <label
              htmlFor="batch-brand-kit-select"
              className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--color-text-secondary)]"
            >
              <Palette className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" />
              <span>{t("brandKit.selectLabel")}</span>
            </label>
            {onOpenBrandKitManager && (
              <button
                type="button"
                onClick={onOpenBrandKitManager}
                className="text-[11px] font-medium text-[var(--color-accent-blue)] hover:underline"
              >
                {t("brandKit.manage")}
              </button>
            )}
          </div>
          <select
            id="batch-brand-kit-select"
            data-testid="batch-brand-kit-select"
            value={selectedBrandKitId}
            onChange={(e) => onSelectBrandKit(e.target.value)}
            className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
          >
            <option value="">{t("brandKit.noneOption")}</option>
            {brandKits.map((kit) => (
              <option key={kit.id} value={kit.id}>
                {kit.name}
              </option>
            ))}
          </select>
          {onToggleApplyBrandLogo && (
            <label className="mt-2.5 flex items-center gap-2 text-[11px] text-[var(--color-text-secondary)]">
              <input
                type="checkbox"
                data-testid="batch-apply-brand-logo"
                checked={applyBrandLogo}
                disabled={!selectedBrandKitId}
                onChange={(e) => onToggleApplyBrandLogo(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-[var(--color-border)] accent-[var(--color-accent-blue)] disabled:opacity-50"
              />
              <span className={!selectedBrandKitId ? "opacity-60" : ""}>
                {t("brandKit.applyLogoToggle")}
              </span>
            </label>
          )}
        </div>
      )}

      <input
        type="text"
        value={jobTitle}
        onChange={(e) => onJobTitleChange(e.target.value)}
        placeholder={t("batch.jobTitlePlaceholder")}
        className="mb-4 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 py-2 text-xs text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
      />

      <div className="space-y-3">
        {steps.map((step, index) => (
          <div
            key={step.key}
            className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-[var(--color-text-primary)]">
                {index + 1}. {t(`batch.steps.${step.step_type}`)}
              </span>
              {steps.length > 1 && (
                <button
                  type="button"
                  aria-label={t("batch.removeStep")}
                  onClick={() => onRemoveStep(step.key)}
                  className="text-[var(--color-text-tertiary)] hover:text-[var(--color-danger-text)]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {step.step_type === "replace_background" && (
              <input
                type="text"
                value={step.prompt}
                onChange={(e) => onUpdateStep(step.key, { prompt: e.target.value })}
                placeholder={t("batch.promptPlaceholder")}
                className="mt-2.5 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-canvas-bg)] px-3 py-1.5 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
              />
            )}

            {step.step_type === "apply_style_preset" && (
              <div className="mt-2.5 flex items-center gap-2">
                <span className="text-[11px] text-[var(--color-text-secondary)]">
                  {t("batch.presetLabel")}:
                </span>
                <select
                  value={step.preset_id}
                  onChange={(e) => onUpdateStep(step.key, { preset_id: e.target.value })}
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-canvas-bg)] px-2.5 py-1 text-xs text-[var(--color-text-primary)]"
                >
                  {PRESET_OPTIONS.map((preset) => (
                    <option key={preset.id} value={preset.id}>
                      {isZh ? preset.labelZh : preset.labelEn}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {step.step_type === "resize_aspect" && (
              <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-[var(--color-text-secondary)]">
                  {t("batch.ratioLabel")}:
                </span>
                {ASPECT_RATIOS.map((ratio) => (
                  <button
                    key={ratio}
                    type="button"
                    onClick={() => onUpdateStep(step.key, { aspect_ratio: ratio })}
                    className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                      step.aspect_ratio === ratio
                        ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)]"
                        : "bg-[var(--color-canvas-bg)] text-[var(--color-text-secondary)]"
                    }`}
                  >
                    {ratio}
                  </button>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Add Step Pills */}
      {steps.length < MAX_PIPELINE_STEPS && (
        <div className="mt-4 flex flex-wrap gap-2">
          {AVAILABLE_STEP_TYPES.map((type) => (
            <button
              key={type}
              type="button"
              onClick={() => onAddStep(type)}
              className="inline-flex items-center gap-1 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--color-text-secondary)] transition-colors hover:border-[var(--color-accent-blue)] hover:text-[var(--color-text-primary)]"
            >
              <Plus className="h-3 w-3" />
              {t(`batch.steps.${type}`)}
            </button>
          ))}
        </div>
      )}

      {submitError && (
        <div role="alert" className="mt-3 text-xs font-medium text-[var(--color-danger-text)]">
          {submitError}
        </div>
      )}

      <div className="mt-5 flex justify-end">
        <button
          type="button"
          disabled={!canStart || isSubmitting}
          onClick={onStartBatch}
          className="inline-flex items-center gap-2 rounded-xl bg-[var(--color-accent-blue)] px-5 py-2.5 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110 disabled:opacity-50"
        >
          {isSubmitting ? (
            <>
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <span>{t("batch.starting")}</span>
            </>
          ) : (
            <>
              <Play className="h-3.5 w-3.5" />
              <span>{t("batch.startBatch")}</span>
            </>
          )}
        </button>
      </div>
    </section>
  );
}
