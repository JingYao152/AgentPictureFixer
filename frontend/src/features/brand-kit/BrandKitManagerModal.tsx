import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Palette, Plus, Trash2, Upload, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  createBrandKitApiBrandKitsPost,
  deleteBrandKitApiBrandKitsBrandKitIdDelete,
  listBrandKitsApiBrandKitsGet,
  updateBrandKitApiBrandKitsBrandKitIdPatch,
  uploadAssetApiAssetsUploadPost,
} from "../../api/generated/sdk.gen";
import type { AssetResponse, BrandKitResponse } from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

export interface BrandKitManagerModalProps {
  isOpen: boolean;
  onClose: () => void;
}

const FONT_OPTIONS = [
  "Inter",
  "Noto Sans SC",
  "Noto Serif SC",
  "Playfair Display",
  "Montserrat",
  "PingFang SC",
] as const;

const MAX_PALETTE_COLORS = 8;

export function BrandKitManagerModal({ isOpen, onClose }: Readonly<BrandKitManagerModalProps>) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const logoInputRef = useRef<HTMLInputElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [primaryFont, setPrimaryFont] = useState<string>("Inter");
  const [stylePrompt, setStylePrompt] = useState("");
  const [palette, setPalette] = useState<string[]>(["#111827", "#2563EB"]);
  const [newColor, setNewColor] = useState("#D9232E");
  const [logoAssetId, setLogoAssetId] = useState<string | null>(null);
  const [isUploadingLogo, setIsUploadingLogo] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isBusy = isSaving || isUploadingLogo;

  const { data: brandKits = [], isLoading } = useQuery({
    queryKey: ["brand-kits"],
    enabled: isOpen,
    queryFn: async () => {
      const res = await listBrandKitsApiBrandKitsGet();
      if (res.error) throw res.error;
      return (res.data as BrandKitResponse[]) ?? [];
    },
  });

  useEffect(() => {
    if (!isOpen) return;
    setEditingId(null);
    setName("");
    setDescription("");
    setPrimaryFont("Inter");
    setStylePrompt("");
    setPalette(["#111827", "#2563EB"]);
    setLogoAssetId(null);
    setError(null);
  }, [isOpen]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (isOpen) {
      previousFocusRef.current = document.activeElement as HTMLElement | null;
      if (!dialog.open) {
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else {
          dialog.setAttribute("open", "");
        }
      }
    } else if (dialog.open || dialog.hasAttribute("open")) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
      previousFocusRef.current?.focus();
    }
  }, [isOpen]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || !isOpen) return;

    const handleCancel = (event: Event) => {
      event.preventDefault();
      if (!isBusy) onClose();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isBusy) {
        event.preventDefault();
        onClose();
      }
    };

    if (typeof dialog.showModal === "function") {
      dialog.addEventListener("cancel", handleCancel);
      return () => {
        dialog.removeEventListener("cancel", handleCancel);
      };
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, isBusy, onClose]);

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setDescription("");
    setPrimaryFont("Inter");
    setStylePrompt("");
    setPalette(["#111827", "#2563EB"]);
    setLogoAssetId(null);
    setError(null);
  };

  const populateForm = (kit: BrandKitResponse) => {
    setEditingId(kit.id);
    setName(kit.name);
    setDescription(kit.description ?? "");
    setPrimaryFont(kit.primary_font || "Inter");
    setStylePrompt(kit.style_prompt ?? "");
    setPalette(kit.palette.length > 0 ? [...kit.palette] : ["#111827"]);
    setLogoAssetId(kit.logo_asset_id ?? null);
    setError(null);
  };

  const handleAddColor = () => {
    const cleaned = newColor.trim().toUpperCase();
    if (!/^#[0-9A-F]{6}$/.test(cleaned)) return;
    if (palette.length >= MAX_PALETTE_COLORS || palette.includes(cleaned)) return;
    setPalette((prev) => [...prev, cleaned]);
  };

  const handleRemoveColor = (color: string) => {
    setPalette((prev) => prev.filter((item) => item !== color));
  };

  const handleLogoUpload = async (file: File | null) => {
    if (!file) return;
    setIsUploadingLogo(true);
    setError(null);
    try {
      const res = await uploadAssetApiAssetsUploadPost({
        body: { file: file as unknown as string },
      });
      const asset = res.data as AssetResponse | undefined;
      if (res.error || !asset?.id) {
        throw res.error ?? new Error(t("brandKit.saveFailed"));
      }
      setLogoAssetId(asset.id);
    } catch (err: unknown) {
      setError(resolveErrorMessage(err, "brandKit.saveFailed"));
    } finally {
      setIsUploadingLogo(false);
      if (logoInputRef.current) logoInputRef.current.value = "";
    }
  };

  const handleSave = async () => {
    const trimmedName = name.trim();
    if (!trimmedName) {
      setError(t("brandKit.nameRequired"));
      return;
    }
    setIsSaving(true);
    setError(null);
    try {
      if (editingId) {
        const res = await updateBrandKitApiBrandKitsBrandKitIdPatch({
          path: { brand_kit_id: editingId },
          body: {
            name: trimmedName,
            description: description.trim(),
            logo_asset_id: logoAssetId,
            palette,
            primary_font: primaryFont.trim() || "Inter",
            style_prompt: stylePrompt.trim(),
          },
        });
        if (res.error) throw res.error;
      } else {
        const res = await createBrandKitApiBrandKitsPost({
          body: {
            name: trimmedName,
            description: description.trim(),
            logo_asset_id: logoAssetId,
            palette,
            primary_font: primaryFont.trim() || "Inter",
            style_prompt: stylePrompt.trim(),
          },
        });
        if (res.error) throw res.error;
      }
      await queryClient.invalidateQueries({ queryKey: ["brand-kits"] });
      resetForm();
    } catch (err: unknown) {
      setError(resolveErrorMessage(err, "brandKit.saveFailed"));
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (kitId: string) => {
    if (deletingId !== null) return;
    setDeletingId(kitId);
    setError(null);
    try {
      const res = await deleteBrandKitApiBrandKitsBrandKitIdDelete({
        path: { brand_kit_id: kitId },
      });
      if (res.error) throw res.error;
      if (editingId === kitId) {
        resetForm();
      }
      await queryClient.invalidateQueries({ queryKey: ["brand-kits"] });
    } catch (err: unknown) {
      setError(resolveErrorMessage(err, "brandKit.deleteFailed"));
    } finally {
      setDeletingId(null);
    }
  };

  if (!isOpen) {
    return <dialog ref={dialogRef} className="hidden" aria-hidden="true" />;
  }

  const hasCustomFont = Boolean(
    primaryFont && !(FONT_OPTIONS as readonly string[]).includes(primaryFont),
  );

  return (
    <dialog
      ref={dialogRef}
      aria-modal="true"
      aria-labelledby="brand-kit-manager-title"
      className="fixed inset-0 z-50 m-auto max-h-[90vh] w-[780px] max-w-[95vw] overflow-hidden rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-elevated)] p-0 text-[var(--color-text-primary)] shadow-2xl backdrop:bg-[var(--color-backdrop)] backdrop:backdrop-blur-md"
    >
      <div className="flex items-center justify-between border-b border-[var(--color-border)] px-6 py-4">
        <div className="flex items-center gap-2.5">
          <Palette className="h-4 w-4 text-[var(--color-accent-blue)]" />
          <div>
            <h2 id="brand-kit-manager-title" className="text-sm font-semibold">
              {t("brandKit.title")}
            </h2>
            <p className="text-[11px] text-[var(--color-text-tertiary)]">
              {t("brandKit.subtitle")}
            </p>
          </div>
        </div>
        <button
          type="button"
          disabled={isBusy}
          onClick={onClose}
          aria-label={t("brandKit.close")}
          className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] disabled:opacity-50"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid max-h-[75vh] grid-cols-1 gap-6 overflow-y-auto p-6 text-xs md:grid-cols-12">
        {/* Left: Saved Brand Kits list */}
        <div className="space-y-3 md:col-span-5">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-[var(--color-text-secondary)]">
              {t("brandKit.navTitle")} ({brandKits.length})
            </span>
            <button
              type="button"
              onClick={resetForm}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--color-surface-muted)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
            >
              <Plus className="h-3 w-3" />
              {t("brandKit.create")}
            </button>
          </div>

          {isLoading ? (
            <div className="flex items-center justify-center py-8 text-[var(--color-text-tertiary)]">
              <Loader2 className="h-4 w-4 animate-spin" />
            </div>
          ) : brandKits.length === 0 ? (
            <p className="rounded-2xl border border-dashed border-[var(--color-border)] p-4 text-[11px] text-[var(--color-text-tertiary)]">
              {t("brandKit.empty")}
            </p>
          ) : (
            <ul className="space-y-2">
              {brandKits.map((kit) => (
                <li
                  key={kit.id}
                  className={`flex items-center justify-between rounded-2xl border p-3 transition-colors ${
                    editingId === kit.id
                      ? "border-[var(--color-accent-blue)] bg-[var(--color-surface-hover)]"
                      : "border-[var(--color-border)] bg-[var(--color-surface-muted)]"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => populateForm(kit)}
                    className="flex flex-1 flex-col items-start gap-1 text-left"
                  >
                    <span className="font-semibold text-[var(--color-text-primary)]">
                      {kit.name}
                    </span>
                    <div className="flex items-center gap-1">
                      {kit.palette.slice(0, 5).map((hex) => (
                        <span
                          key={hex}
                          className="h-3 w-3 rounded-full border border-[var(--color-border)]"
                          style={{ backgroundColor: hex }}
                          title={hex}
                        />
                      ))}
                      <span className="ml-1 text-[10px] text-[var(--color-text-tertiary)]">
                        {kit.primary_font}
                      </span>
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={deletingId !== null || isBusy}
                    onClick={() => void handleDelete(kit.id)}
                    aria-label={`${t("brandKit.delete")} ${kit.name}`}
                    className="ml-2 rounded-lg p-1.5 text-[var(--color-text-tertiary)] hover:bg-[var(--color-danger-surface)] hover:text-[var(--color-danger-text)] disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Right: Create / Edit Form */}
        <div className="space-y-4 md:col-span-7">
          <h3 className="font-semibold text-[var(--color-text-primary)]">
            {editingId ? t("brandKit.edit") : t("brandKit.create")}
          </h3>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="brand-kit-name" className="mb-1 block font-medium">
                {t("brandKit.nameLabel")}
              </label>
              <input
                id="brand-kit-name"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={t("brandKit.namePlaceholder")}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="brand-kit-font" className="mb-1 block font-medium">
                {t("brandKit.primaryFontLabel")}
              </label>
              <select
                id="brand-kit-font"
                value={primaryFont}
                onChange={(e) => setPrimaryFont(e.target.value)}
                className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)]"
              >
                {hasCustomFont && <option value={primaryFont}>{primaryFont}</option>}
                {FONT_OPTIONS.map((font) => (
                  <option key={font} value={font}>
                    {font}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="brand-kit-description" className="mb-1 block font-medium">
              {t("brandKit.descriptionLabel")}
            </label>
            <input
              id="brand-kit-description"
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="brand-kit-style-prompt" className="mb-1 block font-medium">
              {t("brandKit.stylePromptLabel")}
            </label>
            <textarea
              id="brand-kit-style-prompt"
              rows={2}
              value={stylePrompt}
              onChange={(e) => setStylePrompt(e.target.value)}
              placeholder={t("brandKit.stylePromptPlaceholder")}
              className="w-full resize-none rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3 text-xs text-[var(--color-text-primary)] focus:border-[var(--color-accent-blue)] focus:outline-none"
            />
          </div>

          {/* Palette editor */}
          <div>
            <span className="mb-1.5 block font-medium">{t("brandKit.paletteLabel")}</span>
            <div className="flex flex-wrap items-center gap-2">
              {palette.map((color) => (
                <button
                  key={color}
                  type="button"
                  onClick={() => handleRemoveColor(color)}
                  aria-label={t("brandKit.removeColor", { color })}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2.5 py-1 text-[11px] font-mono hover:border-[var(--color-danger-border)]"
                >
                  <span
                    className="h-3 w-3 rounded-full border border-[var(--color-border)]"
                    style={{ backgroundColor: color }}
                  />
                  <span>{color}</span>
                  <X className="h-3 w-3 text-[var(--color-text-tertiary)]" />
                </button>
              ))}
              {palette.length < MAX_PALETTE_COLORS && (
                <div className="inline-flex items-center gap-1">
                  <input
                    type="color"
                    aria-label={t("brandKit.addColor")}
                    value={newColor}
                    onChange={(e) => setNewColor(e.target.value)}
                    className="h-7 w-7 cursor-pointer rounded border border-[var(--color-border)] bg-transparent p-0"
                  />
                  <button
                    type="button"
                    onClick={handleAddColor}
                    className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2 py-1 text-[11px] font-medium hover:bg-[var(--color-surface-hover)]"
                  >
                    {t("brandKit.addColor")}
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Logo upload */}
          <div>
            <span className="mb-1.5 block font-medium">{t("brandKit.logoLabel")}</span>
            <div className="flex items-center gap-3">
              {logoAssetId && (
                <img
                  src={`/api/assets/${logoAssetId}`}
                  alt={t("brandKit.logoLabel")}
                  className="h-10 w-10 rounded-lg border border-[var(--color-border)] object-contain bg-[var(--color-surface-muted)]"
                />
              )}
              <input
                ref={logoInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                className="hidden"
                onChange={(e) => void handleLogoUpload(e.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                disabled={isUploadingLogo}
                onClick={() => logoInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-1.5 text-[11px] font-medium hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
              >
                {isUploadingLogo ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Upload className="h-3.5 w-3.5" />
                )}
                <span>{t("brandKit.uploadLogo")}</span>
              </button>
              {logoAssetId && (
                <button
                  type="button"
                  onClick={() => setLogoAssetId(null)}
                  className="text-[11px] text-[var(--color-text-tertiary)] hover:text-[var(--color-danger-text)]"
                >
                  {t("brandKit.removeLogo")}
                </button>
              )}
            </div>
          </div>

          {error && (
            <p role="alert" className="font-medium text-[var(--color-danger-text)]">
              {error}
            </p>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-[var(--color-border)] pt-4">
            <button
              type="button"
              disabled={isBusy}
              onClick={onClose}
              className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-2 font-semibold hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
            >
              {t("brandKit.cancel")}
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void handleSave()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--color-accent-blue)] px-5 py-2 font-semibold text-[var(--color-text-on-accent)] hover:brightness-110 disabled:opacity-50"
            >
              {isSaving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>{isSaving ? t("brandKit.saving") : t("brandKit.save")}</span>
            </button>
          </div>
        </div>
      </div>
    </dialog>
  );
}
