import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ParseKeys } from "i18next";
import { LogOut, Palette, Plus, Settings, Sparkles, User as UserIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";
import {
  createSessionApiSessionsPost,
  generateCandidatesApiSessionsSessionIdGeneratePost,
  listSessionsApiSessionsGet,
  logoutApiAuthLogoutPost,
  uploadAssetApiAssetsUploadPost,
} from "../../api/generated/sdk.gen";
import type {
  AssetResponse,
  SessionDetailResponse,
  SessionListItem,
} from "../../api/generated/types.gen";
import { BrandKitManagerModal } from "../../features/brand-kit/BrandKitManagerModal";
import { MarketingTemplatesSection } from "../../features/marketing-templates/MarketingTemplatesSection";
import { WorkspaceShowcaseSection } from "../../features/workspace/WorkspaceShowcaseSection";
import { useCurrentUser } from "../../hooks/useCurrentUser";
import { resolveErrorMessage } from "../../i18n/errorMessage";
import { SessionCard } from "./SessionCard";
import { UploadDropzone } from "./UploadDropzone";

interface ShowcaseSample {
  id: string;
  titleKey: ParseKeys;
  imageUrl: string;
  fileName: string;
}

const SHOWCASE_SAMPLES: readonly ShowcaseSample[] = [
  {
    id: "portrait-golden",
    titleKey: "workspace.samples.portrait",
    imageUrl: "/samples/portrait-golden.jpg",
    fileName: "portrait-golden.jpg",
  },
  {
    id: "studio-product",
    titleKey: "workspace.samples.product",
    imageUrl: "/samples/studio-product.jpg",
    fileName: "studio-product.jpg",
  },
  {
    id: "neon-nightscape",
    titleKey: "workspace.samples.night",
    imageUrl: "/samples/neon-nightscape.jpg",
    fileName: "neon-nightscape.jpg",
  },
];

export function WorkspacePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();

  // Prompt state
  const [prompt, setPrompt] = useState("");
  const [aspectRatio, setAspectRatio] = useState("1:1");
  const [candidateCount, setCandidateCount] = useState(4);
  const [isGenerating, setIsGenerating] = useState(false);
  const [genError, setGenError] = useState<string | null>(null);
  const [launchingSampleId, setLaunchingSampleId] = useState<string | null>(null);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [isBrandKitModalOpen, setIsBrandKitModalOpen] = useState(false);

  // Queries
  const { data: user } = useCurrentUser();

  const { data: sessions = [], isLoading: isLoadingSessions } = useQuery({
    queryKey: ["sessions"],
    queryFn: async () => {
      const res = await listSessionsApiSessionsGet();
      if (res.error) throw res.error;
      return (res.data as SessionListItem[]) || [];
    },
  });

  // Logout
  const logoutMutation = useMutation({
    mutationFn: async () => {
      await logoutApiAuthLogoutPost();
    },
    onSuccess: () => {
      queryClient.clear();
      navigate("/login");
    },
  });

  // Create & Generate Project
  const handleCreateWithPrompt = async () => {
    if (!prompt.trim()) return;
    setIsGenerating(true);
    setGenError(null);

    try {
      // 1. Create session
      const title = prompt.trim().slice(0, 36) || t("workspace.defaultProjectTitle");
      const createRes = await createSessionApiSessionsPost({
        body: {
          title,
          canvas_width: aspectRatio === "16:9" ? 1920 : aspectRatio === "4:3" ? 1440 : 1080,
          canvas_height: aspectRatio === "16:9" ? 1080 : aspectRatio === "4:3" ? 1080 : 1080,
        },
      });

      const session = createRes.data as SessionDetailResponse | undefined;
      if (createRes.error || !session?.id) {
        throw new Error(t("workspace.createSessionFailed"));
      }

      // 2. Queue candidate generation
      await generateCandidatesApiSessionsSessionIdGeneratePost({
        path: { session_id: session.id },
        body: {
          prompt: prompt.trim(),
          count: candidateCount,
          aspect_ratio: aspectRatio,
        },
      });

      // 3. Navigate to editor
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/editor/${session.id}`);
    } catch (err: unknown) {
      setGenError(resolveErrorMessage(err, "workspace.generateFailed"));
      setIsGenerating(false);
    }
  };

  // Launch a curated showcase sample session
  const handleLaunchSample = async (sample: ShowcaseSample) => {
    if (launchingSampleId) return;
    setLaunchingSampleId(sample.id);
    setSampleError(null);
    try {
      const response = await fetch(sample.imageUrl);
      if (!response.ok) {
        throw new Error(t("workspace.samples.launchFailed"));
      }
      const blob = await response.blob();
      const file = new File([blob], sample.fileName, { type: "image/jpeg" });
      const uploadRes = await uploadAssetApiAssetsUploadPost({
        body: { file: file as unknown as string },
      });
      const asset = uploadRes.data as AssetResponse | undefined;
      if (uploadRes.error || !asset?.id) {
        throw uploadRes.error ?? new Error(t("workspace.samples.launchFailed"));
      }
      const createRes = await createSessionApiSessionsPost({
        body: {
          title: t(sample.titleKey),
          source_asset_id: asset.id,
          canvas_width: asset.width || 1280,
          canvas_height: asset.height || 960,
        },
      });
      const session = createRes.data as SessionDetailResponse | undefined;
      if (createRes.error || !session?.id) {
        throw createRes.error ?? new Error(t("workspace.samples.launchFailed"));
      }
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/editor/${session.id}`);
    } catch (err: unknown) {
      setSampleError(resolveErrorMessage(err, "workspace.samples.launchFailed"));
      setLaunchingSampleId(null);
    }
  };

  // Create Blank Project
  const handleCreateBlank = async () => {
    try {
      const createRes = await createSessionApiSessionsPost({
        body: {
          title: t("workspace.blankCanvas"),
          canvas_width: 1080,
          canvas_height: 1080,
        },
      });
      const session = createRes.data as SessionDetailResponse | undefined;
      if (createRes.error || !session?.id) {
        throw new Error(t("workspace.createBlankFailed"));
      }
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      navigate(`/editor/${session.id}`);
    } catch (err: unknown) {
      setGenError(resolveErrorMessage(err, "workspace.couldNotCreateSession"));
    }
  };

  return (
    <div className="min-h-screen w-screen bg-[var(--color-canvas-bg)] text-[var(--color-text-primary)]">
      {/* Top Navigation */}
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-canvas-bg-translucent)] px-8 backdrop-blur-xl">
        <div className="flex items-center gap-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-[var(--color-accent-blue)] to-[var(--color-accent-indigo)] shadow-md">
              <span className="text-sm font-bold text-[var(--color-text-primary)]">⌘</span>
            </div>
            <span className="text-base font-semibold tracking-tight text-[var(--color-text-primary)]">
              {t("app.name")}
            </span>
          </div>
          <nav className="flex items-center gap-4 text-sm font-medium">
            <Link
              to="/batch"
              className="text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
            >
              {t("batch.navTitle")}
            </Link>
            <button
              type="button"
              onClick={() => setIsBrandKitModalOpen(true)}
              className="inline-flex items-center gap-1.5 text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
            >
              <Palette className="h-3.5 w-3.5" />
              <span>{t("brandKit.navTitle")}</span>
            </button>
            <Link
              to="/usage"
              className="text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
            >
              {t("usage.navTitle")}
            </Link>
            <Link
              to="/settings"
              className="text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
            >
              {t("workspace.navSettings")}
            </Link>
          </nav>
        </div>

        {/* User profile & actions */}
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
              {user?.avatar_url ? (
                <img
                  src={user.avatar_url}
                  alt={user.display_name || user.email}
                  className="h-full w-full rounded-full object-cover"
                />
              ) : (
                <UserIcon className="h-4 w-4" />
              )}
            </div>
            <span className="hidden text-xs font-medium text-[var(--color-text-primary)] sm:inline-block">
              {user?.display_name || user?.email}
            </span>
          </div>

          <Link
            to="/settings"
            title={t("workspace.accountSettings")}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
          >
            <Settings className="h-4 w-4" />
          </Link>

          <button
            type="button"
            onClick={() => logoutMutation.mutate()}
            title={t("workspace.signOut")}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-danger-surface)] hover:border-[var(--color-danger-border)] hover:text-[var(--color-danger-text)]"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Main Container */}
      <main className="mx-auto max-w-7xl px-8 py-10">
        {/* Hero Section */}
        <div className="mb-14 grid grid-cols-1 gap-8 lg:grid-cols-3">
          {/* Prompt Hub */}
          <div className="flex flex-col justify-between rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl lg:col-span-2">
            <div>
              <div className="mt-5">
                <textarea
                  rows={3}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder={t("workspace.promptPlaceholder")}
                  className="w-full resize-none rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-4 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
                />
              </div>

              {genError && (
                <div className="mt-2 text-xs font-medium text-[var(--color-danger-text)]">
                  {genError}
                </div>
              )}
            </div>

            <div className="mt-6 flex flex-wrap items-center justify-between gap-4 border-t border-[var(--color-border)] pt-5">
              <div className="flex items-center gap-6">
                {/* Ratio selector */}
                <div className="flex items-center gap-2">
                  <span className="text-xs font-medium text-[var(--color-text-tertiary)]">
                    {t("workspace.ratio")}
                  </span>
                  <div className="flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 text-xs">
                    {["1:1", "4:3", "16:9"].map((r) => (
                      <button
                        key={r}
                        type="button"
                        onClick={() => setAspectRatio(r)}
                        className={`rounded-md px-2.5 py-1 transition-all ${
                          aspectRatio === r
                            ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] font-medium shadow-sm"
                            : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
                        }`}
                      >
                        {r}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Candidate count selector */}
                <div className="flex items-center gap-2">
                  <span className="text-xs font-medium text-[var(--color-text-tertiary)]">
                    {t("workspace.candidates")}
                  </span>
                  <div className="flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 text-xs">
                    {[1, 2, 4].map((c) => (
                      <button
                        key={c}
                        type="button"
                        onClick={() => setCandidateCount(c)}
                        className={`rounded-md px-2.5 py-1 transition-all ${
                          candidateCount === c
                            ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] font-medium shadow-sm"
                            : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
                        }`}
                      >
                        {c}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <button
                type="button"
                disabled={isGenerating || !prompt.trim()}
                onClick={handleCreateWithPrompt}
                className="flex h-10 items-center gap-2 rounded-xl bg-[var(--color-accent-blue)] px-5 text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg  transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
              >
                {isGenerating ? (
                  <>
                    <div className="h-4 w-4 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-text-on-accent)]" />
                    <span>{t("workspace.launching")}</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="h-4 w-4" />
                    <span>{t("workspace.createAndGenerate")}</span>
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Drag & Drop Upload Hub */}
          <div className="flex flex-col justify-between rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
            <div className="mt-5 flex-1">
              <UploadDropzone />
            </div>
          </div>
        </div>

        {/* Marketing Scene Templates */}
        <MarketingTemplatesSection />

        {/* Curated Showcase Samples */}
        <WorkspaceShowcaseSection
          samples={SHOWCASE_SAMPLES}
          launchingSampleId={launchingSampleId}
          sampleError={sampleError}
          onLaunchSample={(sample) => {
            void handleLaunchSample(sample);
          }}
        />

        {/* Recent Projects Section */}
        <div>
          <div className="mb-6 flex items-center justify-between">
            <div className="flex items-center gap-3">
              <h2 className="text-lg font-semibold tracking-tight text-[var(--color-text-primary)]">
                {t("workspace.recentProjects")}
              </h2>
            </div>

            <button
              type="button"
              onClick={handleCreateBlank}
              className="flex h-9 items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-xs font-semibold text-[var(--color-text-primary)] transition-all hover:bg-[var(--color-surface-hover)] hover:border-[var(--color-border)] active:scale-[0.98]"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>{t("workspace.blankCanvas")}</span>
            </button>
          </div>

          {isLoadingSessions ? (
            <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {[0, 1, 2, 3].map((i) => (
                <div
                  key={i}
                  className="flex aspect-video animate-pulse rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-surface)]/50"
                />
              ))}
            </div>
          ) : sessions.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--color-border)] bg-[var(--color-glass-surface)]/50 px-6 py-16 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--color-surface-muted)] text-[var(--color-accent-blue)]">
                <Sparkles className="h-5 w-5" />
              </div>
              <h3 className="mt-4 text-sm font-semibold text-[var(--color-text-primary)]">
                {t("workspace.emptyStateTitle")}
              </h3>
              <p className="mt-1 max-w-sm text-xs text-[var(--color-text-secondary)]">
                {t("workspace.emptyStateDescription")}
              </p>
              <button
                type="button"
                onClick={handleCreateBlank}
                className="mt-5 flex h-9 items-center gap-2 rounded-xl bg-[var(--color-accent-blue)] px-4 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110 active:scale-[0.98]"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>{t("workspace.blankCanvas")}</span>
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {sessions.map((session) => (
                <SessionCard key={session.id} session={session} />
              ))}
            </div>
          )}
        </div>
      </main>

      <BrandKitManagerModal
        isOpen={isBrandKitModalOpen}
        onClose={() => setIsBrandKitModalOpen(false)}
      />
    </div>
  );
}
