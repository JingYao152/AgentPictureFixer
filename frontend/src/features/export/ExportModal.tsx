import { Archive, Download, Loader2, Sparkles, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { listExportPresetsApiExportPresetsGet } from "../../api/generated/sdk.gen";
import type { ExportPreset, ExportPresetCatalogResponse } from "../../api/generated/types.gen";
import { GlassIsland } from "../../components/ui/GlassIsland";
import { ScrubberSlider } from "../../components/ui/ScrubberSlider";
import { resolveErrorMessage } from "../../i18n/errorMessage";

export type ExportFormat = "png" | "jpeg" | "webp" | "psd";
export type ExportAiUpscale = "none" | "2x" | "4x";
export type ExportFitMode = "contain" | "cover" | "stretch";

export interface ExportSingleOptions {
  format: ExportFormat;
  scale: number;
  quality: number;
  presetId?: string;
  targetWidth?: number;
  targetHeight?: number;
  fitMode?: ExportFitMode;
  backgroundColor?: string | null;
  aiUpscale?: ExportAiUpscale;
}

export interface ExportModalProps {
  isOpen: boolean;
  candidateCount?: number;
  onClose: () => void;
  onExportSingle: (options: ExportSingleOptions) => Promise<void>;
  /** Resolves with the number of items the archive could not include. */
  onExportBatchZip?: () => Promise<number>;
}

const UPSCALE_OPTIONS: ReadonlyArray<{
  value: ExportAiUpscale;
  labelKey: "exportModal.upscaleOff" | "exportModal.upscale2x" | "exportModal.upscale4x";
}> = [
  { value: "none", labelKey: "exportModal.upscaleOff" },
  { value: "2x", labelKey: "exportModal.upscale2x" },
  { value: "4x", labelKey: "exportModal.upscale4x" },
];

export function ExportModal({
  isOpen,
  candidateCount = 0,
  onClose,
  onExportSingle,
  onExportBatchZip,
}: ExportModalProps) {
  const { t, i18n } = useTranslation();
  const isZh = i18n.language.toLowerCase().startsWith("zh");
  const [presets, setPresets] = useState<ExportPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState<string>("");
  const [format, setFormat] = useState<ExportFormat>("png");
  const [scale, setScale] = useState<number>(1.0);
  const [quality, setQuality] = useState<number>(90);
  const [aiUpscale, setAiUpscale] = useState<ExportAiUpscale>("none");
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [partialFailureCount, setPartialFailureCount] = useState<number | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setExportError(null);
    setPartialFailureCount(null);
    let active = true;
    void listExportPresetsApiExportPresetsGet()
      .then((res) => {
        if (!active || res.error) return;
        const payload = res.data as ExportPresetCatalogResponse | undefined;
        if (payload?.presets) {
          setPresets(payload.presets);
        }
      })
      .catch(() => {
        // Keep manual export functional if preset catalog is unreachable
      });
    return () => {
      active = false;
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isExporting) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isExporting, isOpen, onClose]);

  if (!isOpen) return null;

  const selectedPreset = presets.find((p) => p.id === selectedPresetId) ?? null;

  const handleSelectPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    const match = presets.find((p) => p.id === presetId);
    if (match) {
      setFormat(match.format);
      setQuality(match.quality);
      setScale(1.0);
    }
  };

  const handleSelectFormat = (nextFormat: ExportFormat) => {
    setFormat(nextFormat);
    if (nextFormat === "psd") {
      setSelectedPresetId("");
      setAiUpscale("none");
    }
  };

  const runExport = async (task: () => Promise<void>) => {
    setIsExporting(true);
    setExportError(null);
    setPartialFailureCount(null);
    try {
      await task();
      onClose();
    } catch (error: unknown) {
      setExportError(resolveErrorMessage(error, "exportModal.failed"));
    } finally {
      setIsExporting(false);
    }
  };

  const runBatchExport = async () => {
    if (!onExportBatchZip) return;
    setIsExporting(true);
    setExportError(null);
    setPartialFailureCount(null);
    try {
      const failedCount = await onExportBatchZip();
      if (failedCount > 0) {
        setPartialFailureCount(failedCount);
      } else {
        onClose();
      }
    } catch (error: unknown) {
      setExportError(resolveErrorMessage(error, "exportModal.failed"));
    } finally {
      setIsExporting(false);
    }
  };

  const buildSingleOptions = (): ExportSingleOptions => ({
    format,
    scale,
    quality,
    presetId: selectedPresetId || undefined,
    aiUpscale: format === "psd" ? "none" : aiUpscale,
  });

  return (
    <AnimatePresence>
      <dialog
        open
        aria-modal="true"
        aria-labelledby="export-modal-title"
        className="fixed inset-0 z-50 m-0 flex h-full w-full max-h-none max-w-none items-center justify-center border-none bg-[var(--color-backdrop)] p-4 backdrop-blur-md"
      >
        <motion.div
          initial={{ opacity: 0, scale: 0.95, y: 15 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.95, y: 15 }}
          className="w-[440px] max-w-[95vw]"
        >
          <GlassIsland elevated className="p-5 flex flex-col gap-4 text-xs">
            {/* Header */}
            <div className="flex items-center justify-between pb-3 border-b border-[var(--color-border)]">
              <div className="flex items-center gap-2">
                <div className="w-5 h-5 rounded-md bg-gradient-to-tr from-[var(--color-accent-blue)] to-[var(--color-accent-indigo)] flex items-center justify-center shadow-sm">
                  <Sparkles className="w-3 h-3 text-[var(--color-text-primary)]" />
                </div>
                <span
                  id="export-modal-title"
                  className="font-semibold text-sm text-[var(--color-text-primary)]"
                >
                  {t("exportModal.title")}
                </span>
              </div>
              <button
                type="button"
                disabled={isExporting}
                onClick={onClose}
                aria-label={t("exportModal.close")}
                className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors disabled:opacity-50"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Commercial Platform Preset Selector */}
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="export-platform-preset"
                className="font-medium text-[var(--color-text-secondary)]"
              >
                {t("exportModal.platformPreset")}
              </label>
              <select
                id="export-platform-preset"
                data-testid="export-preset-select"
                value={selectedPresetId}
                onChange={(e) => handleSelectPreset(e.target.value)}
                className="w-full rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] px-2.5 py-2 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
              >
                <option value="">{t("exportModal.customPreset")}</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {`${isZh ? preset.name_zh : preset.name_en} (${preset.width}×${preset.height} · ${preset.format.toUpperCase()})`}
                  </option>
                ))}
              </select>
              {selectedPreset && (
                <p className="text-[11px] text-[var(--color-text-tertiary)]">
                  {isZh ? selectedPreset.description_zh : selectedPreset.description_en}
                </p>
              )}
            </div>

            {/* Format Selection */}
            <div className="flex flex-col gap-1.5">
              <span className="font-medium text-[var(--color-text-secondary)]">
                {t("exportModal.fileFormat")}
              </span>
              <div className="grid grid-cols-4 gap-1.5 p-1 rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] border border-[var(--color-border-subtle)]">
                {(["png", "jpeg", "webp", "psd"] as ExportFormat[]).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    aria-pressed={format === fmt}
                    onClick={() => handleSelectFormat(fmt)}
                    className={`py-1.5 rounded-[var(--radius-control)] font-medium uppercase transition-all ${
                      format === fmt
                        ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] shadow-sm"
                        : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
                    }`}
                  >
                    {fmt}
                  </button>
                ))}
              </div>
            </div>

            {/* Scale Multiplier Selection (Custom mode) */}
            {!selectedPreset && (
              <div className="flex flex-col gap-1.5">
                <span className="font-medium text-[var(--color-text-secondary)]">
                  {t("exportModal.resolutionScale")}
                </span>
                <div className="grid grid-cols-3 gap-1.5 p-1 rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] border border-[var(--color-border-subtle)]">
                  {[
                    { value: 1.0, label: "1×" },
                    { value: 2.0, label: "2×" },
                    { value: 4.0, label: "4×" },
                  ].map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      aria-pressed={scale === item.value}
                      onClick={() => setScale(item.value)}
                      className={`py-1.5 rounded-[var(--radius-control)] font-medium transition-all ${
                        scale === item.value
                          ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                          : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
                      }`}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* AI Super-Resolution Selector */}
            {format !== "psd" && (
              <fieldset className="flex flex-col gap-1.5 border-0 p-0 m-0">
                <legend className="mb-1.5 font-medium text-[var(--color-text-secondary)]">
                  {t("exportModal.aiUpscale")}
                </legend>
                <div className="grid grid-cols-3 gap-1.5 p-1 rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] border border-[var(--color-border-subtle)]">
                  {UPSCALE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      data-testid={`export-upscale-${opt.value}`}
                      aria-pressed={aiUpscale === opt.value}
                      onClick={() => setAiUpscale(opt.value)}
                      className={`py-1.5 rounded-[var(--radius-control)] font-medium transition-all ${
                        aiUpscale === opt.value
                          ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] shadow-sm"
                          : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
                      }`}
                    >
                      {t(opt.labelKey)}
                    </button>
                  ))}
                </div>
              </fieldset>
            )}

            {/* Quality Slider for JPEG / WebP */}
            {format !== "png" && format !== "psd" && (
              <div className="pt-1">
                <ScrubberSlider
                  label={t("exportModal.compressionQuality")}
                  min={10}
                  max={100}
                  defaultValue={90}
                  unit="%"
                  value={quality}
                  onChange={setQuality}
                />
              </div>
            )}

            {/* Action Buttons */}
            {partialFailureCount !== null && (
              <output className="block rounded-[var(--radius-control)] border border-[var(--color-accent-amber)]/40 bg-[var(--color-accent-amber)]/10 px-2.5 py-2 text-[11px] leading-relaxed text-[var(--color-accent-amber)]">
                {t("exportModal.partialFailure", { count: partialFailureCount })}
              </output>
            )}
            {exportError && (
              <p
                role="alert"
                className="rounded-[var(--radius-control)] border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] px-2.5 py-2 text-[11px] leading-relaxed text-[var(--color-danger-text)]"
              >
                {exportError}
              </p>
            )}
            <div className="flex flex-col gap-2 pt-3 border-t border-[var(--color-border)]">
              <button
                type="button"
                disabled={isExporting}
                onClick={() => void runExport(() => onExportSingle(buildSingleOptions()))}
                className="w-full flex items-center justify-center gap-2 py-2.5 rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] hover:brightness-110 text-[var(--color-text-on-accent)] font-semibold text-xs shadow-md transition-all disabled:opacity-60"
              >
                {isExporting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Download className="w-4 h-4" />
                )}
                <span>
                  {isExporting ? t("exportModal.exporting") : t("exportModal.downloadMaster")}
                </span>
              </button>

              {candidateCount > 0 && onExportBatchZip && (
                <button
                  type="button"
                  disabled={isExporting}
                  onClick={() => void runBatchExport()}
                  className="w-full flex items-center justify-center gap-2 py-2 rounded-[var(--radius-pill)] bg-[var(--color-surface-hover)] hover:bg-[var(--color-surface-active)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] text-xs font-medium transition-all disabled:opacity-60"
                >
                  <Archive className="w-3.5 h-3.5" />
                  <span>{t("exportModal.downloadAllCandidates")}</span>
                </button>
              )}
            </div>
          </GlassIsland>
        </motion.div>
      </dialog>
    </AnimatePresence>
  );
}

export default ExportModal;
