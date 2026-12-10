import { Check, Eye, Sparkles, X } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { GlassIsland } from "../../components/ui/GlassIsland";

export interface CandidateItem {
  id: string;
  url: string;
  blurhash?: string;
}

export interface CandidateDrawerProps {
  candidates: CandidateItem[];
  selectedId?: string | null;
  docked?: boolean;
  onSelectCandidate: (candidate: CandidateItem) => void;
  onInsertCandidate?: (candidate: CandidateItem) => void;
  onClose: () => void;
  className?: string;
}

export function CandidateDrawer({
  candidates,
  selectedId,
  docked = false,
  onSelectCandidate,
  onInsertCandidate,
  onClose,
  className,
}: CandidateDrawerProps) {
  const { t } = useTranslation();
  const [previewCandidate, setPreviewCandidate] = useState<{
    candidate: CandidateItem;
    index: number;
  } | null>(null);

  useEffect(() => {
    if (!previewCandidate) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPreviewCandidate(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previewCandidate]);

  useEffect(() => {
    if (!previewCandidate) return;
    const stillExists = candidates.some((cand) => cand.id === previewCandidate.candidate.id);
    if (!stillExists) {
      setPreviewCandidate(null);
    }
  }, [candidates, previewCandidate]);

  if (candidates.length === 0) return null;

  const positionClass = docked
    ? "pointer-events-auto relative z-40 max-w-full"
    : "fixed bottom-24 left-1/2 -translate-x-1/2 z-40 max-w-[90vw]";

  return (
    <>
      <GlassIsland
        data-testid="candidate-drawer"
        className={`${positionClass} p-3 shadow-2xl flex flex-col gap-2.5 ${className || ""}`}
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: 20 }}
      >
        <div className="flex items-center justify-between px-1 text-xs">
          <div className="flex items-center gap-1.5 text-[var(--color-text-primary)] font-semibold">
            <Sparkles className="w-3.5 h-3.5 text-[var(--color-accent-blue)]" />
            <span>{t("candidateDrawer.title")}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
            title={t("candidateDrawer.dismiss")}
            aria-label={t("candidateDrawer.dismiss")}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        <div className="flex items-start gap-2.5 overflow-x-auto py-1 custom-scrollbar">
          {candidates.map((cand, idx) => {
            const isSelected = selectedId === cand.id;

            return (
              <div key={cand.id} className="flex shrink-0 flex-col items-stretch gap-1">
                <motion.button
                  type="button"
                  whileHover={{ scale: 1.04 }}
                  whileTap={{ scale: 0.98 }}
                  onClick={() => onSelectCandidate(cand)}
                  className={`relative w-20 h-20 rounded-[var(--radius-control)] overflow-hidden border-2 cursor-pointer transition-all shadow-md shrink-0 ${
                    isSelected
                      ? "border-[var(--color-accent-blue)] ring-2 ring-[var(--color-accent-blue)]/50"
                      : "border-[var(--color-border)] hover:border-[var(--color-border-strong)]"
                  }`}
                >
                  <img
                    src={cand.url}
                    alt={t("candidateDrawer.candidateAlt", { index: idx + 1 })}
                    className="w-full h-full object-cover"
                  />

                  {isSelected && (
                    <div className="absolute top-1 right-1 w-4 h-4 rounded-full bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] flex items-center justify-center shadow">
                      <Check className="w-2.5 h-2.5" />
                    </div>
                  )}
                </motion.button>

                <div className="flex items-center justify-between gap-1">
                  <button
                    type="button"
                    onClick={() => setPreviewCandidate({ candidate: cand, index: idx })}
                    title={t("candidateDrawer.preview")}
                    aria-label={t("candidateDrawer.previewCandidate", { index: idx + 1 })}
                    className="flex h-6 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-1.5 text-[10px] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                  >
                    <Eye className="h-3 w-3" />
                  </button>
                  {onInsertCandidate && (
                    <button
                      type="button"
                      onClick={() => onInsertCandidate(cand)}
                      className="flex-1 truncate rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-1.5 py-1 text-[9px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)]"
                    >
                      {t("candidateDrawer.insertAsLayer")}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </GlassIsland>

      {previewCandidate && (
        <div
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              setPreviewCandidate(null);
            }
          }}
          className="fixed inset-0 z-[70] flex items-center justify-center bg-[var(--color-backdrop)] p-4 backdrop-blur-sm"
        >
          <dialog
            open
            aria-modal="true"
            aria-label={t("candidateDrawer.previewTitle")}
            className="m-0 flex max-w-[min(520px,92vw)] border-0 bg-transparent p-0 text-inherit"
          >
            <GlassIsland
              surface="popover"
              elevated
              className="flex w-full flex-col gap-3 p-4 shadow-2xl"
            >
              <div className="flex items-center justify-between gap-4 border-b border-[var(--color-border)] pb-2">
                <span className="text-xs font-semibold text-[var(--color-text-primary)]">
                  {t("candidateDrawer.candidateAlt", { index: previewCandidate.index + 1 })}
                </span>
                <button
                  type="button"
                  onClick={() => setPreviewCandidate(null)}
                  aria-label={t("candidateDrawer.closePreview")}
                  title={t("candidateDrawer.closePreview")}
                  className="rounded-full p-1 text-[var(--color-text-tertiary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="flex items-center justify-center overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-artboard-bg)] p-2">
                <img
                  src={previewCandidate.candidate.url}
                  alt={t("candidateDrawer.candidateAlt", { index: previewCandidate.index + 1 })}
                  className="max-h-[min(420px,55vh)] max-w-[min(460px,84vw)] object-contain"
                />
              </div>

              <div className="flex items-center justify-end gap-2">
                {onInsertCandidate && (
                  <button
                    type="button"
                    onClick={() => {
                      onInsertCandidate(previewCandidate.candidate);
                      setPreviewCandidate(null);
                    }}
                    className="rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 py-1.5 text-xs font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)]"
                  >
                    {t("candidateDrawer.insertAsLayer")}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    onSelectCandidate(previewCandidate.candidate);
                    setPreviewCandidate(null);
                  }}
                  className="rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] px-4 py-1.5 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-sm transition-all hover:brightness-110"
                >
                  {t("candidateDrawer.applyToCanvas")}
                </button>
              </div>
            </GlassIsland>
          </dialog>
        </div>
      )}
    </>
  );
}

export default CandidateDrawer;
