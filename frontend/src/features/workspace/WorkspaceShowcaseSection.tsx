import type { ParseKeys } from "i18next";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

export interface ShowcaseSampleItem {
  id: string;
  imageUrl: string;
  titleKey: ParseKeys;
}

export interface WorkspaceShowcaseSectionProps<T extends ShowcaseSampleItem = ShowcaseSampleItem> {
  samples: readonly T[];
  launchingSampleId: string | null;
  sampleError: string | null;
  onLaunchSample: (sample: T) => void;
}

/** Curated built-in sample project launcher grid on the Workspace page. */
export function WorkspaceShowcaseSection<T extends ShowcaseSampleItem = ShowcaseSampleItem>({
  samples,
  launchingSampleId,
  sampleError,
  onLaunchSample,
}: Readonly<WorkspaceShowcaseSectionProps<T>>) {
  const { t } = useTranslation();

  return (
    <section aria-label={t("workspace.samples.title")} className="mb-12">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold tracking-tight text-[var(--color-text-primary)]">
          {t("workspace.samples.title")}
        </h2>
        {sampleError && (
          <span role="alert" className="text-xs font-medium text-[var(--color-danger-text)]">
            {sampleError}
          </span>
        )}
      </div>
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-3">
        {samples.map((sample) => {
          const isLaunching = launchingSampleId === sample.id;
          return (
            <button
              key={sample.id}
              type="button"
              disabled={launchingSampleId !== null}
              onClick={() => onLaunchSample(sample)}
              className="group relative overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] text-left transition-all hover:border-[var(--color-accent-blue)]/60 hover:shadow-xl disabled:opacity-60"
            >
              <div className="aspect-[4/3] w-full overflow-hidden bg-[var(--color-surface-muted)]">
                <img
                  src={sample.imageUrl}
                  alt=""
                  className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.03]"
                />
              </div>
              <div className="flex items-center justify-between px-4 py-3">
                <span className="text-xs font-semibold text-[var(--color-text-primary)]">
                  {t(sample.titleKey)}
                </span>
                {isLaunching && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--color-accent-blue)]" />
                )}
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
