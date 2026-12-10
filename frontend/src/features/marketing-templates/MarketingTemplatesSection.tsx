import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LayoutTemplate, Pencil, Plus, Sparkles, Trash2, Type } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  deleteMarketingTemplateApiMarketingTemplatesTemplateIdDelete,
  listMarketingTemplatesApiMarketingTemplatesGet,
} from "../../api/generated/sdk.gen";
import type {
  MarketingTemplate,
  MarketingTemplateCatalogResponse,
} from "../../api/generated/types.gen";
import { CustomTemplateModal } from "./CustomTemplateModal";
import { MarketingTemplateModal } from "./MarketingTemplateModal";

type MarketingCategory = MarketingTemplate["category"];

const CATEGORY_TABS: readonly ("all" | MarketingCategory)[] = [
  "all",
  "ecommerce_hero",
  "lifestyle_scene",
  "model_showcase",
  "promo_poster",
];

export function MarketingTemplatesSection() {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [activeCategory, setActiveCategory] = useState<"all" | MarketingCategory>("all");
  const [selectedTemplate, setSelectedTemplate] = useState<MarketingTemplate | null>(null);
  const [customModalOpen, setCustomModalOpen] = useState(false);
  const [editingCustom, setEditingCustom] = useState<MarketingTemplate | null>(null);

  const isZh = i18n.language.toLowerCase().startsWith("zh");

  const handleDeleteCustom = async (templateId: string) => {
    const res = await deleteMarketingTemplateApiMarketingTemplatesTemplateIdDelete({
      path: { template_id: templateId },
    });
    if (!res.error) {
      await queryClient.invalidateQueries({ queryKey: ["marketing-templates"] });
    }
  };

  const { data: templates = [], isLoading } = useQuery({
    queryKey: ["marketing-templates", activeCategory],
    queryFn: async () => {
      const res = await listMarketingTemplatesApiMarketingTemplatesGet({
        query: activeCategory === "all" ? undefined : { category: activeCategory },
      });
      if (res.error) throw res.error;
      const payload = res.data as MarketingTemplateCatalogResponse | undefined;
      return payload?.templates ?? [];
    },
  });

  return (
    <section aria-label={t("marketingTemplates.title")} className="mb-12">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <LayoutTemplate className="h-4 w-4 text-[var(--color-accent-blue)]" />
            <h2 className="text-lg font-semibold tracking-tight text-[var(--color-text-primary)]">
              {t("marketingTemplates.title")}
            </h2>
          </div>
          <p className="mt-1 text-xs text-[var(--color-text-secondary)]">
            {t("marketingTemplates.subtitle")}
          </p>
        </div>

        {/* Category filter pills + New Custom Template */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-1">
            {CATEGORY_TABS.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setActiveCategory(cat)}
                className={`rounded-lg px-3 py-1 text-xs font-medium transition-all ${
                  activeCategory === cat
                    ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                    : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
                }`}
              >
                {cat === "all"
                  ? t("marketingTemplates.allCategories")
                  : t(`marketingTemplates.categories.${cat}`)}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => {
              setEditingCustom(null);
              setCustomModalOpen(true);
            }}
            className="flex items-center gap-1 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)]"
          >
            <Plus className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" />
            <span>{t("marketingTemplates.newCustom")}</span>
          </button>
        </div>
      </div>

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((idx) => (
            <div
              key={idx}
              className="h-44 animate-pulse rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-surface)]/50"
            />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {templates.map((tpl) => {
            const name = isZh ? tpl.name_zh : tpl.name_en;
            const description = isZh ? tpl.description_zh : tpl.description_en;
            const hasText = (tpl.default_text_layers?.length ?? 0) > 0;
            return (
              <div
                key={tpl.id}
                className="group relative flex flex-col justify-between overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] text-left transition-all hover:border-[var(--color-accent-blue)]/60 hover:shadow-xl"
              >
                {tpl.is_custom && (
                  <div className="absolute right-2.5 top-2.5 z-10 flex items-center gap-1">
                    <button
                      type="button"
                      aria-label={t("marketingTemplates.editTemplate")}
                      onClick={() => {
                        setEditingCustom(tpl);
                        setCustomModalOpen(true);
                      }}
                      className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)] backdrop-blur-md transition-colors hover:brightness-110"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      aria-label={t("marketingTemplates.deleteTemplate")}
                      onClick={() => void handleDeleteCustom(tpl.id)}
                      className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)] backdrop-blur-md transition-colors hover:bg-[var(--color-danger-surface)] hover:text-[var(--color-danger-text)]"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                )}

                <button
                  type="button"
                  onClick={() => setSelectedTemplate(tpl)}
                  className="flex flex-1 flex-col text-left"
                >
                  <div
                    className="flex h-24 w-full flex-col justify-between p-4"
                    style={{ background: tpl.accent_gradient }}
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="rounded-md bg-[var(--color-backdrop)] px-2 py-0.5 text-[11px] font-semibold text-[var(--color-text-on-accent)] backdrop-blur-md">
                        {tpl.aspect_ratio}
                      </span>
                      {tpl.is_custom && (
                        <span className="rounded-md bg-[var(--color-surface-active)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--color-text-on-accent)] backdrop-blur-md">
                          {t("marketingTemplates.customBadge")}
                        </span>
                      )}
                      {hasText && !tpl.is_custom && (
                        <span
                          title={t("marketingTemplates.includeTextOverlay")}
                          className="ml-auto flex h-6 w-6 items-center justify-center rounded-md bg-[var(--color-surface-active)] text-[var(--color-text-on-accent)] backdrop-blur-md"
                        >
                          <Type className="h-3.5 w-3.5" />
                        </span>
                      )}
                    </div>
                    <span className="text-sm font-semibold tracking-tight text-[var(--color-text-on-accent)]">
                      {name}
                    </span>
                  </div>

                  <div className="flex flex-1 flex-col justify-between gap-3 p-4">
                    <p className="line-clamp-2 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                      {description}
                    </p>
                    <div className="flex items-center justify-between text-[11px] font-medium">
                      <span className="text-[var(--color-text-tertiary)]">
                        {tpl.canvas_width}×{tpl.canvas_height}
                      </span>
                      <span className="flex items-center gap-1 text-[var(--color-accent-blue)] group-hover:underline">
                        <Sparkles className="h-3 w-3" />
                        {t("marketingTemplates.launch")}
                      </span>
                    </div>
                  </div>
                </button>
              </div>
            );
          })}
        </div>
      )}

      {selectedTemplate && (
        <MarketingTemplateModal
          template={selectedTemplate}
          onClose={() => setSelectedTemplate(null)}
        />
      )}

      {customModalOpen && (
        <CustomTemplateModal
          initialTemplate={editingCustom}
          onClose={() => {
            setCustomModalOpen(false);
            setEditingCustom(null);
          }}
        />
      )}
    </section>
  );
}
