import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LayoutTemplate, Loader2, Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  createMarketingTemplateApiMarketingTemplatesPost,
  listBrandKitsApiBrandKitsGet,
  updateMarketingTemplateApiMarketingTemplatesTemplateIdPatch,
} from "../../api/generated/sdk.gen";
import type { BrandKitResponse, MarketingTemplate } from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

type MarketingCategory = MarketingTemplate["category"];
type MarketingAspectRatio = MarketingTemplate["aspect_ratio"];

interface CustomTemplateModalProps {
  initialTemplate?: MarketingTemplate | null;
  onClose: () => void;
}

const CATEGORIES: readonly MarketingCategory[] = [
  "ecommerce_hero",
  "lifestyle_scene",
  "model_showcase",
  "promo_poster",
];

const ASPECT_RATIOS: readonly MarketingAspectRatio[] = ["1:1", "4:5", "9:16"];

export function CustomTemplateModal({ initialTemplate, onClose }: CustomTemplateModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const isEditing = Boolean(initialTemplate?.is_custom);

  const [name, setName] = useState(initialTemplate?.name_en ?? "");
  const [description, setDescription] = useState(initialTemplate?.description_en ?? "");
  const [category, setCategory] = useState<MarketingCategory>(
    initialTemplate?.category ?? "ecommerce_hero",
  );
  const [aspectRatio, setAspectRatio] = useState<MarketingAspectRatio>(
    initialTemplate?.aspect_ratio ?? "1:1",
  );
  const [promptTemplate, setPromptTemplate] = useState(
    initialTemplate?.prompt_template ??
      "Commercial studio photography of {subject}, clean backdrop, crisp lighting",
  );
  const [defaultSubject, setDefaultSubject] = useState(initialTemplate?.default_subject_en ?? "");
  const [brandKitId, setBrandKitId] = useState<string>(initialTemplate?.brand_kit_id ?? "");
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: brandKits = [] } = useQuery({
    queryKey: ["brand-kits"],
    queryFn: async () => {
      const res = await listBrandKitsApiBrandKitsGet();
      if (res.error) throw res.error;
      return (res.data as BrandKitResponse[]) ?? [];
    },
  });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isSaving) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isSaving, onClose]);

  const handleSubmit = async () => {
    const trimmedName = name.trim();
    const trimmedPrompt = promptTemplate.trim();
    if (!trimmedName || !trimmedPrompt) {
      setError(t("marketingTemplates.customRequiredError"));
      return;
    }

    setError(null);
    setIsSaving(true);
    try {
      if (isEditing && initialTemplate) {
        const res = await updateMarketingTemplateApiMarketingTemplatesTemplateIdPatch({
          path: { template_id: initialTemplate.id },
          body: {
            name: trimmedName,
            description: description.trim(),
            category,
            aspect_ratio: aspectRatio,
            prompt_template: trimmedPrompt,
            default_subject: defaultSubject.trim(),
            brand_kit_id: brandKitId || null,
          },
        });
        if (res.error) throw res.error;
      } else {
        const res = await createMarketingTemplateApiMarketingTemplatesPost({
          body: {
            name: trimmedName,
            description: description.trim(),
            category,
            aspect_ratio: aspectRatio,
            prompt_template: trimmedPrompt,
            default_subject: defaultSubject.trim(),
            brand_kit_id: brandKitId || null,
          },
        });
        if (res.error) throw res.error;
      }
      await queryClient.invalidateQueries({ queryKey: ["marketing-templates"] });
      onClose();
    } catch (err) {
      setError(resolveErrorMessage(err, "marketingTemplates.saveFailed"));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <dialog
      open
      aria-modal="true"
      aria-labelledby="custom-template-modal-title"
      className="fixed inset-0 z-50 m-0 flex h-full w-full max-h-none max-w-none items-center justify-center border-none bg-[var(--color-backdrop)] p-4 backdrop-blur-sm"
    >
      <div className="w-full max-w-lg overflow-hidden rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-elevated)] text-[var(--color-text-primary)] shadow-2xl backdrop-blur-2xl">
        <div className="flex items-center justify-between border-b border-[var(--color-border)] px-6 py-4">
          <div className="flex items-center gap-2">
            <LayoutTemplate className="h-4 w-4 text-[var(--color-accent-blue)]" />
            <h3 id="custom-template-modal-title" className="text-sm font-semibold">
              {isEditing
                ? t("marketingTemplates.editCustomTitle")
                : t("marketingTemplates.createCustomTitle")}
            </h3>
          </div>
          <button
            type="button"
            disabled={isSaving}
            onClick={onClose}
            aria-label={t("marketingTemplates.cancel")}
            className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-6 text-xs">
          <div>
            <label htmlFor="custom-tpl-name" className="mb-1.5 block font-medium">
              {t("marketingTemplates.customNameLabel")}
            </label>
            <input
              id="custom-tpl-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t("marketingTemplates.customNamePlaceholder")}
              className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 py-2 text-sm text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="custom-tpl-category" className="mb-1.5 block font-medium">
                {t("marketingTemplates.categoryLabel")}
              </label>
              <select
                id="custom-tpl-category"
                value={category}
                onChange={(e) => setCategory(e.target.value as MarketingCategory)}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
              >
                {CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {t(`marketingTemplates.categories.${cat}`)}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="custom-tpl-ratio" className="mb-1.5 block font-medium">
                {t("marketingTemplates.ratioLabel")}
              </label>
              <select
                id="custom-tpl-ratio"
                value={aspectRatio}
                onChange={(e) => setAspectRatio(e.target.value as MarketingAspectRatio)}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
              >
                {ASPECT_RATIOS.map((ratio) => (
                  <option key={ratio} value={ratio}>
                    {ratio}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="custom-tpl-prompt" className="mb-1.5 block font-medium">
              {t("marketingTemplates.promptTemplateLabel")}
            </label>
            <textarea
              id="custom-tpl-prompt"
              rows={3}
              value={promptTemplate}
              onChange={(e) => setPromptTemplate(e.target.value)}
              className="w-full resize-none rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="custom-tpl-subject" className="mb-1.5 block font-medium">
                {t("marketingTemplates.defaultSubjectLabel")}
              </label>
              <input
                id="custom-tpl-subject"
                type="text"
                value={defaultSubject}
                onChange={(e) => setDefaultSubject(e.target.value)}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
              />
            </div>
            <div>
              <label htmlFor="custom-tpl-desc" className="mb-1.5 block font-medium">
                {t("marketingTemplates.descriptionLabel")}
              </label>
              <input
                id="custom-tpl-desc"
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label htmlFor="custom-tpl-brand-kit" className="mb-1.5 block font-medium">
              {t("brandKit.selectLabel")}
            </label>
            <select
              id="custom-tpl-brand-kit"
              data-testid="custom-template-brand-kit-select"
              value={brandKitId}
              onChange={(e) => setBrandKitId(e.target.value)}
              className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
            >
              <option value="">{t("brandKit.noneOption")}</option>
              {brandKits.map((kit) => (
                <option key={kit.id} value={kit.id}>
                  {kit.name}
                </option>
              ))}
            </select>
          </div>

          {error && (
            <div role="alert" className="font-medium text-[var(--color-danger-text)]">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-3 border-t border-[var(--color-border)] pt-4">
            <button
              type="button"
              disabled={isSaving}
              onClick={onClose}
              className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-2 font-semibold hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
            >
              {t("marketingTemplates.cancel")}
            </button>
            <button
              type="button"
              disabled={isSaving}
              onClick={() => void handleSubmit()}
              className="flex items-center gap-1.5 rounded-xl bg-[var(--color-accent-blue)] px-5 py-2 font-semibold text-[var(--color-text-on-accent)] hover:brightness-110 disabled:opacity-50"
            >
              {isSaving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              <span>{t("marketingTemplates.saveCustom")}</span>
            </button>
          </div>
        </div>
      </div>
    </dialog>
  );
}
