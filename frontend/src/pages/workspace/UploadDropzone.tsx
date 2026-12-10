import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ImagePlus, UploadCloud } from "lucide-react";
import { type ChangeEvent, type DragEvent, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import {
  createSessionApiSessionsPost,
  importPsdSessionApiSessionsImportPsdPost,
  uploadAssetApiAssetsUploadPost,
} from "../../api/generated/sdk.gen";
import type { AssetResponse, SessionDetailResponse } from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

export function UploadDropzone() {
  const [isDragging, setIsDragging] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();

  const uploadMutation = useMutation({
    mutationFn: async (file: File) => {
      const title = file.name.replace(/\.[^/.]+$/, "") || t("workspace.defaultProjectTitle");
      if (file.name.toLowerCase().endsWith(".psd")) {
        const psdRes = await importPsdSessionApiSessionsImportPsdPost({
          body: { file: file as unknown as string, title },
        });
        const session = psdRes.data as SessionDetailResponse | undefined;
        if (psdRes.error || !session?.id) {
          throw psdRes.error ?? new Error(t("workspace.createEditingSessionFailed"));
        }
        return session;
      }

      // 1. Upload asset
      const uploadRes = await uploadAssetApiAssetsUploadPost({
        body: { file: file as unknown as string },
      });
      const asset = uploadRes.data as AssetResponse | undefined;
      if (uploadRes.error || !asset?.id) {
        throw new Error(
          (uploadRes.error as { detail?: string })?.detail || t("workspace.uploadFailed"),
        );
      }

      // 2. Create session with uploaded asset as source
      const sessionRes = await createSessionApiSessionsPost({
        body: {
          title,
          source_asset_id: asset.id,
          canvas_width: asset.width,
          canvas_height: asset.height,
        },
      });
      const session = sessionRes.data as SessionDetailResponse | undefined;
      if (sessionRes.error || !session?.id) {
        throw sessionRes.error ?? new Error(t("workspace.createEditingSessionFailed"));
      }
      return session;
    },
    onSuccess: (session) => {
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/editor/${session.id}`);
    },
    onError: (err: unknown) => {
      setUploadError(resolveErrorMessage(err, "workspace.uploadFailed"));
    },
  });

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const file = files[0];
    const isPsd = file.name.toLowerCase().endsWith(".psd");
    if (!isPsd && !file.type.startsWith("image/")) {
      setUploadError(t("workspace.unsupportedFile"));
      return;
    }
    setUploadError(null);
    uploadMutation.mutate(file);
  };

  const handleDragOver = (e: DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (e: DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    handleFiles(e.dataTransfer.files);
  };

  const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
    handleFiles(e.target.files);
  };

  return (
    <button
      type="button"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      onClick={() => fileInputRef.current?.click()}
      className={`group relative flex w-full cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed p-6 text-center transition-all ${
        isDragging
          ? "border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/10"
          : "border-[var(--color-border)] bg-[var(--color-surface-muted)] hover:border-[var(--color-border-strong)] hover:bg-[var(--color-surface-hover)]"
      }`}
    >
      <input
        ref={fileInputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp,.psd,image/vnd.adobe.photoshop"
        onChange={handleChange}
        className="hidden"
      />

      <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-[var(--color-surface-hover)] text-[var(--color-text-primary)] transition-transform group-hover:scale-110">
        {uploadMutation.isPending ? (
          <div className="h-6 w-6 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-accent-blue)]" />
        ) : isDragging ? (
          <UploadCloud className="h-6 w-6 text-[var(--color-accent-blue)]" />
        ) : (
          <ImagePlus className="h-6 w-6 text-[var(--color-text-primary)]" />
        )}
      </div>

      <span className="text-sm font-medium text-[var(--color-text-primary)]">
        {uploadMutation.isPending ? t("workspace.processing") : t("workspace.dropHint")}
      </span>
      <span className="mt-1 text-xs text-[var(--color-text-secondary)]">
        {t("workspace.supportsFormats")}
      </span>

      {uploadError && (
        <span className="mt-2 text-xs font-medium text-[var(--color-danger-text)]">
          {uploadError}
        </span>
      )}
    </button>
  );
}
