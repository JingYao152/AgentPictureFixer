import { Loader2, Upload, X } from "lucide-react";
import type { RefObject } from "react";
import { useTranslation } from "react-i18next";

export interface BatchUploadedItem {
  assetId: string;
  filename: string;
  previewUrl: string;
}

export interface BatchUploadSectionProps {
  items: readonly BatchUploadedItem[];
  isUploading: boolean;
  uploadError: string | null;
  fileInputRef: RefObject<HTMLInputElement | null>;
  onFilesSelected: (files: FileList | null) => void;
  onRemoveItem: (assetId: string) => void;
  onClearAll: () => void;
}

/** Multi-file drag-and-drop uploader and thumbnail grid for Batch Studio. */
export function BatchUploadSection({
  items,
  isUploading,
  uploadError,
  fileInputRef,
  onFilesSelected,
  onRemoveItem,
  onClearAll,
}: Readonly<BatchUploadSectionProps>) {
  const { t } = useTranslation();

  return (
    <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-sm font-semibold">{t("batch.uploadTitle")}</h2>
        <div className="flex items-center gap-3">
          <span className="rounded-lg bg-[var(--color-surface-muted)] px-2.5 py-1 text-xs font-medium text-[var(--color-text-secondary)]">
            {t("batch.countBadge", { count: items.length })}
          </span>
          {items.length > 0 && (
            <button
              type="button"
              onClick={onClearAll}
              className="text-xs font-medium text-[var(--color-danger-text)] hover:underline"
            >
              {t("batch.clearAll")}
            </button>
          )}
        </div>
      </div>

      <label
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          onFilesSelected(e.dataTransfer.files);
        }}
        className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-8 text-center transition-colors hover:border-[var(--color-accent-blue)]"
      >
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          multiple
          className="hidden"
          onChange={(e) => onFilesSelected(e.target.files)}
        />
        {isUploading ? (
          <Loader2 className="h-6 w-6 animate-spin text-[var(--color-accent-blue)]" />
        ) : (
          <Upload className="h-6 w-6 text-[var(--color-accent-blue)]" />
        )}
        <span className="mt-2 text-xs font-medium text-[var(--color-text-secondary)]">
          {isUploading ? t("batch.uploading") : t("batch.uploadHint")}
        </span>
      </label>

      {uploadError && (
        <div role="alert" className="mt-2 text-xs font-medium text-[var(--color-danger-text)]">
          {uploadError}
        </div>
      )}

      {items.length > 0 && (
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {items.map((item) => (
            <div
              key={item.assetId}
              className="group relative overflow-hidden rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)]"
            >
              <img
                src={item.previewUrl}
                alt={item.filename}
                className="aspect-square w-full object-cover"
              />
              <button
                type="button"
                onClick={() => onRemoveItem(item.assetId)}
                aria-label={t("batch.removeImage", { filename: item.filename })}
                className="absolute right-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)] opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
              <div className="truncate px-2 py-1 text-[11px] text-[var(--color-text-secondary)]">
                {item.filename}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
