import { useQuery } from "@tanstack/react-query";
import type { ParseKeys } from "i18next";
import { CircleAlert, CircleCheck } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { getProviderCapabilitiesApiProvidersCapabilitiesGet } from "../../api/generated/sdk.gen";
import type { ProviderCapabilitiesResponse, VisionTask } from "../../api/generated/types.gen";
import { APPLE_SPRING } from "../../components/ui/GlassIsland";

const TASK_CAPABILITY_KEYS: Record<VisionTask, ParseKeys> = {
  generate: "provider.capability.generate",
  remove_background: "provider.capability.remove_background",
  segment: "provider.capability.segment",
  decompose_layers: "provider.capability.decompose_layers",
  ocr: "provider.capability.ocr",
  inpaint: "provider.capability.inpaint",
  relight: "provider.capability.relight",
  upscale: "provider.capability.upscale",
};

const PROFILE_LABEL_KEYS: Record<string, ParseKeys> = {
  budget: "provider.profile.budget",
  performance: "provider.profile.performance",
  custom: "provider.profile.custom",
};

/** Compact TopNav provider capability trigger with an on-demand glass details popover. */
export function ProviderCapabilityBadge() {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const separator = i18n.language.startsWith("zh") ? "、" : ", ";

  const { data } = useQuery<ProviderCapabilitiesResponse | null>({
    queryKey: ["provider-capabilities"],
    queryFn: async () => {
      const res = await getProviderCapabilitiesApiProvidersCapabilitiesGet({
        throwOnError: true as const,
      });
      return (res.data as unknown as ProviderCapabilitiesResponse) ?? null;
    },
    retry: 1,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  if (!data || data.tasks.length === 0) return null;

  const taskLabel = (task: VisionTask) => t(TASK_CAPABILITY_KEYS[task]);
  const mockTasks = data.tasks.filter((item) => item.resolves_to_mock);
  const realTasks = data.tasks.filter((item) => !item.resolves_to_mock);
  const hasMock = mockTasks.length > 0;

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-label={t("provider.statusTrigger")}
        title={t("provider.statusTrigger")}
        className={`flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-pill)] border px-2.5 py-1 text-[11px] font-medium transition-colors ${
          hasMock
            ? "border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] text-[var(--color-warning-text)] hover:brightness-95"
            : "border-[var(--color-success-border)] bg-[var(--color-success-surface)] text-[var(--color-success-text)] hover:brightness-95"
        }`}
      >
        {hasMock ? (
          <CircleAlert className="h-3 w-3 shrink-0" />
        ) : (
          <CircleCheck className="h-3 w-3 shrink-0" />
        )}
        <span className="hidden md:inline">
          {t(hasMock ? "provider.mockBadge" : "provider.realBadge")}
        </span>
      </button>

      <AnimatePresence>
        {open && (
          <motion.section
            aria-label={t("provider.statusTrigger")}
            initial={{ opacity: 0, y: -6, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -6, scale: 0.97 }}
            transition={APPLE_SPRING}
            className="absolute right-0 top-full z-50 mt-2 w-72 rounded-[var(--radius-island)] border border-[var(--color-glass-highlight)] bg-[var(--color-glass-popover)] p-3 text-[11px] leading-relaxed shadow-[var(--shadow-island)] backdrop-blur-2xl"
          >
            <div className="mb-2 flex items-center justify-between border-b border-[var(--color-border)] pb-1.5">
              <span className="font-semibold text-[var(--color-text-primary)]">
                {t("provider.statusTrigger")}
              </span>
              <span className="rounded-full bg-[var(--color-surface-muted)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-text-secondary)]">
                {t(PROFILE_LABEL_KEYS[data.profile] ?? "provider.profile.custom")}
              </span>
            </div>

            <div className="flex flex-col gap-2">
              {hasMock ? (
                <div className="flex items-start gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] px-2 py-1.5 text-[var(--color-warning-text)]">
                  <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    {t("editor.mockTasks", {
                      tasks: mockTasks.map((item) => taskLabel(item.task)).join(separator),
                    })}
                  </span>
                </div>
              ) : (
                <div className="flex items-center gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-success-border)] bg-[var(--color-success-surface)] px-2 py-1.5 text-[var(--color-success-text)]">
                  <CircleCheck className="h-3.5 w-3.5 shrink-0" />
                  <span>{t("editor.allTasksReal")}</span>
                </div>
              )}

              {realTasks.length > 0 && (
                <p className="text-[var(--color-text-secondary)]">
                  {t("editor.realTasks", {
                    tasks: realTasks
                      .map((item) => `${taskLabel(item.task)} (${item.providers.join("/")})`)
                      .join(separator),
                  })}
                </p>
              )}
            </div>
          </motion.section>
        )}
      </AnimatePresence>
    </div>
  );
}

export default ProviderCapabilityBadge;
