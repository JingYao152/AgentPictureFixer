import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CheckCircle2,
  Copy,
  Cpu,
  KeyRound,
  LogOut,
  PlugZap,
  ShieldCheck,
  Trash2,
  User,
} from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";
import {
  createPersonalAccessTokenApiAuthTokensPost,
  getProviderSettingsApiProvidersSettingsGet,
  listAccessTokensApiAuthTokensGet,
  listSsoProvidersApiAuthSsoProvidersGet,
  logoutApiAuthLogoutPost,
  putProviderSettingsApiProvidersSettingsPut,
  revokeAccessTokenApiAuthTokensTokenIdDelete,
  testProviderSettingsApiProvidersSettingsTestPost,
  updateMeApiAuthMePatch,
} from "../../api/generated/sdk.gen";
import type {
  ApiTokenResponse,
  CreateTokenResponse,
  ProviderConnectivityResponse,
  ProviderSettingsResponse,
  SsoProvidersResponse,
  UpdateProviderSettingsRequest,
} from "../../api/generated/types.gen";
import { FullScreenLoader } from "../../components/ui/FullScreenLoader";
import { LanguageToggle } from "../../components/ui/LanguageToggle";
import { ThemeToggle } from "../../components/ui/ThemeToggle";
import { useCurrentUser } from "../../hooks/useCurrentUser";
import { resolveErrorMessage } from "../../i18n/errorMessage";

type ProviderId = "dashscope" | "fal" | "nvidia" | "openai";

const PROVIDER_OPTIONS = [
  { id: "dashscope", labelKey: "settings.providerDashscope" },
  { id: "fal", labelKey: "settings.providerFal" },
  { id: "nvidia", labelKey: "settings.providerNvidia" },
  { id: "openai", labelKey: "settings.providerOpenai" },
] as const satisfies readonly { id: ProviderId; labelKey: string }[];

const PROFILE_OPTIONS = ["budget", "performance", "custom"] as const;

const PROFILE_LABELS = {
  budget: "settings.profileBudget",
  performance: "settings.profilePerformance",
  custom: "settings.profileCustom",
} as const;

const inputClass =
  "h-10 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30";

function ProviderSettingsSection() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [profileDraft, setProfileDraft] = useState<string>("");
  const [keyDrafts, setKeyDrafts] = useState<Partial<Record<ProviderId, string>>>({});
  const [modelDrafts, setModelDrafts] = useState<Partial<Record<ProviderId, string>>>({});
  const [testResults, setTestResults] = useState<
    Partial<Record<ProviderId, { reachable: boolean; detail: string }>>
  >({});
  const [saved, setSaved] = useState(false);

  const { data: settingsData, isLoading } = useQuery({
    queryKey: ["providers", "settings"],
    queryFn: async () => {
      const res = await getProviderSettingsApiProvidersSettingsGet();
      if (res.error) throw res.error;
      return res.data as unknown as ProviderSettingsResponse;
    },
  });

  useEffect(() => {
    if (settingsData) {
      setProfileDraft(settingsData.profile);
    }
  }, [settingsData]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const providers: Record<string, { api_key?: string; model?: string }> = {};
      for (const provider of PROVIDER_OPTIONS) {
        const key = keyDrafts[provider.id]?.trim();
        if (key) {
          providers[provider.id] = {
            ...(providers[provider.id] ?? {}),
            api_key: key,
          };
        }
        const model = modelDrafts[provider.id]?.trim();
        if (model) {
          providers[provider.id] = {
            ...(providers[provider.id] ?? {}),
            model,
          };
        }
      }
      const body: UpdateProviderSettingsRequest = {
        profile: profileDraft as UpdateProviderSettingsRequest["profile"],
        providers,
      };
      const res = await putProviderSettingsApiProvidersSettingsPut({ body });
      if (res.error) throw res.error;
      return res.data as unknown as ProviderSettingsResponse;
    },
    onSuccess: () => {
      setKeyDrafts({});
      setModelDrafts({});
      setSaved(true);
      queryClient.invalidateQueries({ queryKey: ["providers", "settings"] });
      queryClient.invalidateQueries({ queryKey: ["providers", "capabilities"] });
    },
    onError: () => setSaved(false),
  });

  const clearMutation = useMutation({
    mutationFn: async (provider: ProviderId) => {
      const res = await putProviderSettingsApiProvidersSettingsPut({
        body: { providers: { [provider]: { api_key: "" } } },
      });
      if (res.error) throw res.error;
      return res.data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["providers", "settings"] }),
  });

  const testMutation = useMutation({
    mutationFn: async (provider: ProviderId) => {
      const res = await testProviderSettingsApiProvidersSettingsTestPost({
        body: { provider },
      });
      if (res.error) throw res.error;
      return res.data as unknown as ProviderConnectivityResponse;
    },
    onSuccess: (data) => {
      if (data) {
        setTestResults((current) => ({
          ...current,
          [data.provider]: { reachable: data.reachable, detail: data.detail },
        }));
      }
    },
  });

  return (
    <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
          <Cpu className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
            {t("settings.aiProvidersTitle")}
          </h2>
          <p className="mt-1 text-xs text-[var(--color-text-tertiary)]">
            {t("settings.aiProvidersDescription")}
          </p>
        </div>
      </div>

      {saved && (
        <div className="mt-4 flex items-center gap-2 rounded-xl border border-[var(--color-success-border)] bg-[var(--color-success-surface)] p-3 text-xs text-[var(--color-success-text)]">
          <CheckCircle2 className="h-4 w-4" />
          <span>{t("settings.providerSaved")}</span>
        </div>
      )}

      <div className="mt-6">
        <label
          htmlFor="settings-provider-profile"
          className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
        >
          {t("settings.providerProfile")}
        </label>
        <select
          id="settings-provider-profile"
          value={profileDraft}
          disabled={isLoading}
          onChange={(event) => setProfileDraft(event.target.value)}
          className={inputClass}
        >
          {PROFILE_OPTIONS.map((profile) => (
            <option key={profile} value={profile}>
              {t(PROFILE_LABELS[profile])}
            </option>
          ))}
        </select>
      </div>

      <div className="mt-6 flex flex-col gap-4">
        {PROVIDER_OPTIONS.map((provider) => {
          const entry = settingsData?.providers.find((row) => row.provider === provider.id);
          const result = testResults[provider.id];
          return (
            <div
              key={provider.id}
              className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-[var(--color-text-primary)]">
                    {t(provider.labelKey)}
                  </span>
                  <span className="rounded-full border border-[var(--color-border)] px-2 py-0.5 text-[10px] uppercase tracking-wide text-[var(--color-text-tertiary)]">
                    {entry?.source === "user"
                      ? t("settings.providerSourceUser")
                      : entry?.source === "global"
                        ? t("settings.providerSourceGlobal")
                        : t("settings.providerNotConfigured")}
                  </span>
                </div>
                <span className="font-mono text-xs text-[var(--color-text-secondary)]">
                  {entry?.masked_key ?? t("settings.providerNotConfigured")}
                </span>
              </div>

              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                <input
                  type="password"
                  aria-label={`${t(provider.labelKey)} ${t("settings.providerKeyPlaceholder")}`}
                  value={keyDrafts[provider.id] ?? ""}
                  onChange={(event) =>
                    setKeyDrafts((current) => ({
                      ...current,
                      [provider.id]: event.target.value,
                    }))
                  }
                  placeholder={t("settings.providerKeyPlaceholder")}
                  className={inputClass}
                />
                <input
                  type="text"
                  aria-label={`${t(provider.labelKey)} ${t("settings.providerModelPlaceholder")}`}
                  value={modelDrafts[provider.id] ?? ""}
                  onChange={(event) =>
                    setModelDrafts((current) => ({
                      ...current,
                      [provider.id]: event.target.value,
                    }))
                  }
                  placeholder={entry?.model ?? t("settings.providerModelPlaceholder")}
                  className={inputClass}
                />
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => testMutation.mutate(provider.id)}
                  disabled={testMutation.isPending}
                  className="flex h-9 items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-hover)] px-3 text-xs font-semibold text-[var(--color-text-primary)] transition-all hover:bg-[var(--color-surface-active)] active:scale-[0.98] disabled:opacity-50"
                >
                  <PlugZap className="h-3.5 w-3.5" />
                  {testMutation.isPending && testMutation.variables === provider.id
                    ? t("settings.providerTesting")
                    : t("settings.providerTest")}
                </button>
                {entry?.source === "user" && (
                  <button
                    type="button"
                    onClick={() => clearMutation.mutate(provider.id)}
                    disabled={clearMutation.isPending}
                    className="flex h-9 items-center gap-1.5 rounded-xl border border-[var(--color-danger-border)] px-3 text-xs font-semibold text-[var(--color-danger-text)] transition-all hover:bg-[var(--color-danger-surface)] active:scale-[0.98] disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {t("settings.providerClear")}
                  </button>
                )}
                {result && (
                  <span
                    className={`text-xs font-medium ${
                      result.reachable
                        ? "text-[var(--color-success-text)]"
                        : "text-[var(--color-danger-text)]"
                    }`}
                  >
                    {result.reachable
                      ? t("settings.providerReachable")
                      : t("settings.providerUnreachable")}
                    {" · "}
                    {result.detail}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <div className="mt-6 flex justify-end">
        <button
          type="button"
          onClick={() => saveMutation.mutate()}
          disabled={saveMutation.isPending || isLoading}
          className="flex h-10 items-center justify-center rounded-xl bg-[var(--color-accent-blue)] px-5 text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
        >
          {saveMutation.isPending ? t("settings.providerSaving") : t("settings.providerSave")}
        </button>
      </div>
      {saveMutation.isError && (
        <p className="mt-2 text-right text-xs text-[var(--color-danger-text)]">
          {t("settings.providerSaveFailed")}
        </p>
      )}
    </div>
  );
}

function McpTokensSection() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [tokenName, setTokenName] = useState("");
  const [issued, setIssued] = useState<CreateTokenResponse | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const { data: tokensData } = useQuery({
    queryKey: ["auth", "tokens"],
    queryFn: async () => {
      const res = await listAccessTokensApiAuthTokensGet();
      if (res.error) throw res.error;
      return (res.data as unknown as ApiTokenResponse[]) ?? [];
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      const res = await createPersonalAccessTokenApiAuthTokensPost({
        body: { name: tokenName.trim() || "MCP Access Token" },
      });
      if (res.error) throw res.error;
      return res.data as unknown as CreateTokenResponse;
    },
    onSuccess: (data) => {
      setIssued(data);
      setTokenName("");
      queryClient.invalidateQueries({ queryKey: ["auth", "tokens"] });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: async (tokenId: string) => {
      const res = await revokeAccessTokenApiAuthTokensTokenIdDelete({
        path: { token_id: tokenId },
      });
      if (res.error) throw res.error;
      return res.data;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["auth", "tokens"] });
    },
  });

  const mcpConfig = issued
    ? JSON.stringify(
        {
          mcpServers: {
            "ai-photo-studio": {
              url: `${window.location.origin}/mcp`,
              headers: { Authorization: `Bearer ${issued.token}` },
            },
          },
        },
        null,
        2,
      )
    : "";

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(key);
    } catch {
      setCopied(null);
    }
  };

  const tokens = tokensData ?? [];

  return (
    <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
          <KeyRound className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
            {t("settings.mcpTokensTitle")}
          </h2>
          <p className="mt-1 text-xs text-[var(--color-text-tertiary)]">
            {t("settings.mcpTokensDescription")}
          </p>
        </div>
      </div>

      <div className="mt-6 flex flex-col gap-3">
        {tokens.length === 0 ? (
          <span className="text-xs text-[var(--color-text-tertiary)]">
            {t("settings.mcpNoTokens")}
          </span>
        ) : (
          tokens.map((token) => (
            <div
              key={token.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-4"
            >
              <div>
                <div className="text-sm font-medium text-[var(--color-text-primary)]">
                  {token.name}
                </div>
                <div className="mt-0.5 font-mono text-xs text-[var(--color-text-tertiary)]">
                  {token.token_prefix}…
                </div>
                <div className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
                  {token.last_used_at
                    ? t("settings.mcpLastUsed", {
                        date: new Date(token.last_used_at).toLocaleDateString(),
                      })
                    : t("settings.mcpNeverUsed")}
                </div>
              </div>
              <button
                type="button"
                onClick={() => revokeMutation.mutate(token.id)}
                disabled={revokeMutation.isPending}
                className="flex h-9 items-center gap-1.5 rounded-xl border border-[var(--color-danger-border)] px-3 text-xs font-semibold text-[var(--color-danger-text)] transition-all hover:bg-[var(--color-danger-surface)] active:scale-[0.98] disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {revokeMutation.isPending ? t("settings.mcpRevoking") : t("settings.mcpRevoke")}
              </button>
            </div>
          ))
        )}
      </div>

      <div className="mt-6 flex flex-wrap items-end gap-3">
        <div className="min-w-48 flex-1">
          <label
            htmlFor="settings-token-name"
            className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
          >
            {t("settings.mcpTokenNamePlaceholder")}
          </label>
          <input
            id="settings-token-name"
            type="text"
            value={tokenName}
            onChange={(event) => setTokenName(event.target.value)}
            placeholder="Claude Code"
            className={inputClass}
          />
        </div>
        <button
          type="button"
          onClick={() => createMutation.mutate()}
          disabled={createMutation.isPending}
          className="flex h-10 items-center justify-center rounded-xl bg-[var(--color-accent-blue)] px-5 text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
        >
          {createMutation.isPending ? t("settings.mcpCreating") : t("settings.mcpCreateToken")}
        </button>
      </div>
      {createMutation.isError && (
        <p className="mt-2 text-xs text-[var(--color-danger-text)]">
          {t("settings.mcpCreateFailed")}
        </p>
      )}

      {issued && (
        <div className="mt-6 rounded-2xl border border-[var(--color-accent-blue)]/40 bg-[var(--color-surface-muted)] p-4">
          <h3 className="text-sm font-semibold text-[var(--color-text-primary)]">
            {t("settings.mcpTokenOnce")}
          </h3>
          <div className="mt-3 flex gap-2">
            <input
              readOnly
              value={issued.token}
              aria-label={t("settings.mcpTokenOnce")}
              className={`${inputClass} font-mono`}
            />
            <button
              type="button"
              onClick={() => copyText("token", issued.token)}
              className="flex h-10 shrink-0 items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-hover)] px-3 text-xs font-semibold text-[var(--color-text-primary)]"
            >
              <Copy className="h-3.5 w-3.5" />
              {copied === "token" ? t("settings.mcpCopied") : t("settings.mcpCopy")}
            </button>
          </div>

          <div className="mt-4">
            <h4 className="text-xs font-semibold text-[var(--color-text-secondary)]">
              {t("settings.mcpConfigTitle")}
            </h4>
            <p className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
              {t("settings.mcpConfigHint")}
            </p>
            <pre className="mt-2 overflow-x-auto rounded-xl border border-[var(--color-border)] bg-[var(--color-canvas-bg)] p-3 text-[11px] leading-relaxed text-[var(--color-text-secondary)]">
              {mcpConfig}
            </pre>
            <button
              type="button"
              onClick={() => copyText("config", mcpConfig)}
              className="mt-2 flex h-9 items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-hover)] px-3 text-xs font-semibold text-[var(--color-text-primary)]"
            >
              <Copy className="h-3.5 w-3.5" />
              {copied === "config" ? t("settings.mcpCopied") : t("settings.mcpCopy")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function SettingsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();

  const [displayName, setDisplayName] = useState("");
  const [avatarUrl, setAvatarUrl] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [profileSuccess, setProfileSuccess] = useState<string | null>(null);
  const [passwordSuccess, setPasswordSuccess] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const { data: user, isLoading } = useCurrentUser();

  const { data: ssoData } = useQuery({
    queryKey: ["auth", "sso-providers"],
    queryFn: async () => {
      const res = await listSsoProvidersApiAuthSsoProvidersGet();
      if (res.error) throw res.error;
      return res.data;
    },
  });

  useEffect(() => {
    if (user) {
      setDisplayName(user.display_name || "");
      setAvatarUrl(user.avatar_url || "");
    }
  }, [user]);

  const updateProfileMutation = useMutation({
    mutationFn: async () => {
      const res = await updateMeApiAuthMePatch({
        body: {
          display_name: displayName.trim() || undefined,
          avatar_url: avatarUrl.trim() || undefined,
        },
      });
      if (res.error) throw res.error;
      return res.data;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
      setProfileSuccess(t("settings.profileUpdated"));
      setErrorMessage(null);
    },
    onError: (err: unknown) => {
      setErrorMessage(resolveErrorMessage(err, "settings.profileUpdateFailed"));
      setProfileSuccess(null);
    },
  });

  const updatePasswordMutation = useMutation({
    mutationFn: async () => {
      if (!newPassword || newPassword.length < 6) {
        throw new Error(t("settings.passwordTooShort"));
      }
      const res = await updateMeApiAuthMePatch({
        body: { password: newPassword },
      });
      if (res.error) throw res.error;
      return res.data;
    },
    onSuccess: () => {
      setPasswordSuccess(t("settings.passwordUpdated"));
      setNewPassword("");
      setErrorMessage(null);
    },
    onError: (err: unknown) => {
      setErrorMessage(resolveErrorMessage(err, "settings.passwordUpdateFailed"));
      setPasswordSuccess(null);
    },
  });

  const logoutMutation = useMutation({
    mutationFn: async () => {
      await logoutApiAuthLogoutPost();
    },
    onSuccess: () => {
      queryClient.clear();
      navigate("/login");
    },
  });

  const handleProfileSubmit = (e: FormEvent) => {
    e.preventDefault();
    setProfileSuccess(null);
    updateProfileMutation.mutate();
  };

  const handlePasswordSubmit = (e: FormEvent) => {
    e.preventDefault();
    setPasswordSuccess(null);
    updatePasswordMutation.mutate();
  };

  if (isLoading) {
    return <FullScreenLoader />;
  }

  const ssoProviders: string[] =
    (ssoData as unknown as SsoProvidersResponse | undefined)?.providers || [];

  return (
    <div className="min-h-screen w-screen bg-[var(--color-canvas-bg)] text-[var(--color-text-primary)]">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-canvas-bg-translucent)] px-8 backdrop-blur-xl">
        <div className="flex items-center gap-4">
          <Link
            to="/workspace"
            className="flex items-center gap-2 text-sm font-medium text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
          >
            <ArrowLeft className="h-4 w-4" />
            <span>{t("settings.backToWorkspace")}</span>
          </Link>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold tracking-tight text-[var(--color-text-primary)]">
            {t("settings.title")}
          </span>
        </div>
      </header>

      {/* Main Settings Body */}
      <main className="mx-auto max-w-3xl px-8 py-10">
        {errorMessage && (
          <div className="mb-6 rounded-2xl border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] p-4 text-xs font-medium text-[var(--color-danger-text)]">
            {errorMessage}
          </div>
        )}

        <div className="flex flex-col gap-8">
          {/* Section 0: Appearance */}
          <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
            <div className="flex items-center justify-between gap-4">
              <div>
                <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
                  {t("settings.appearance")}
                </h2>
              </div>
              <ThemeToggle />
            </div>
            <div className="mt-6 flex items-center justify-between gap-4 border-t border-[var(--color-border)] pt-6">
              <div>
                <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
                  {t("settings.language")}
                </h2>
              </div>
              <LanguageToggle />
            </div>
          </div>

          {/* Section 1: Profile */}
          <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
                <User className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
                  {t("settings.profile")}
                </h2>
              </div>
            </div>

            {profileSuccess && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-[var(--color-success-border)] bg-[var(--color-success-surface)] p-3 text-xs text-[var(--color-success-text)]">
                <CheckCircle2 className="h-4 w-4" />
                <span>{profileSuccess}</span>
              </div>
            )}

            <form onSubmit={handleProfileSubmit} className="mt-6 flex flex-col gap-4">
              <div>
                <label
                  htmlFor="settings-email"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
                >
                  {t("settings.emailReadOnly")}
                </label>
                <input
                  id="settings-email"
                  type="email"
                  disabled
                  value={user?.email || ""}
                  className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-secondary)] opacity-60 cursor-not-allowed"
                />
              </div>

              <div>
                <label
                  htmlFor="settings-displayName"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
                >
                  {t("settings.displayName")}
                </label>
                <input
                  id="settings-displayName"
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder={t("settings.displayNamePlaceholder")}
                  className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
                />
              </div>

              <div>
                <label
                  htmlFor="settings-avatarUrl"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
                >
                  {t("settings.avatarUrl")}
                </label>
                <input
                  id="settings-avatarUrl"
                  type="url"
                  value={avatarUrl}
                  onChange={(e) => setAvatarUrl(e.target.value)}
                  placeholder={t("settings.avatarUrlPlaceholder")}
                  className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
                />
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={updateProfileMutation.isPending}
                  className="flex h-10 items-center justify-center rounded-xl bg-[var(--color-accent-blue)] px-5 text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg  transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
                >
                  {updateProfileMutation.isPending
                    ? t("settings.saving")
                    : t("settings.saveProfile")}
                </button>
              </div>
            </form>
          </div>

          <ProviderSettingsSection />

          {/* Section 2: Security & Password */}
          <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
                <KeyRound className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
                  {t("settings.security")}
                </h2>
              </div>
            </div>

            {passwordSuccess && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-[var(--color-success-border)] bg-[var(--color-success-surface)] p-3 text-xs text-[var(--color-success-text)]">
                <CheckCircle2 className="h-4 w-4" />
                <span>{passwordSuccess}</span>
              </div>
            )}

            <form onSubmit={handlePasswordSubmit} className="mt-6 flex flex-col gap-4">
              <div>
                <label
                  htmlFor="settings-newPassword"
                  className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
                >
                  {t("settings.newPassword")}
                </label>
                <input
                  id="settings-newPassword"
                  type="password"
                  required
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="••••••••"
                  className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
                />
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={updatePasswordMutation.isPending || !newPassword}
                  className="flex h-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] px-5 text-sm font-semibold text-[var(--color-text-primary)] border border-[var(--color-border)] transition-all hover:bg-[var(--color-surface-active)] active:scale-[0.98] disabled:opacity-50"
                >
                  {updatePasswordMutation.isPending
                    ? t("settings.updating")
                    : t("settings.updatePassword")}
                </button>
              </div>
            </form>
          </div>

          <McpTokensSection />

          {/* Section 3: Connected SSO Channels */}
          <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-8 backdrop-blur-2xl">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--color-surface-hover)] text-[var(--color-text-primary)]">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-[var(--color-text-primary)]">
                  {t("settings.sso")}
                </h2>
              </div>
            </div>

            <div className="mt-6 flex flex-col gap-3">
              {ssoProviders.length === 0 ? (
                <span className="text-xs text-[var(--color-text-tertiary)]">
                  {t("settings.noSsoProviders")}
                </span>
              ) : (
                ssoProviders.map((p) => (
                  <div
                    key={p}
                    className="flex items-center justify-between rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-4 text-sm"
                  >
                    <span className="capitalize font-medium text-[var(--color-text-primary)]">
                      {t("settings.providerSso", { provider: p })}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Section 4: Sign Out */}
          <div className="flex items-center justify-between rounded-3xl border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] p-6 backdrop-blur-2xl">
            <div>
              <h3 className="text-sm font-semibold text-[var(--color-text-primary)]">
                {t("settings.signOutTitle")}
              </h3>
            </div>
            <button
              type="button"
              onClick={() => logoutMutation.mutate()}
              className="flex h-10 items-center gap-2 rounded-xl border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] px-4 text-xs font-semibold text-[var(--color-danger-text)] transition-all hover:bg-[var(--color-danger-surface)] active:scale-[0.98]"
            >
              <LogOut className="h-4 w-4" />
              <span>{t("settings.signOut")}</span>
            </button>
          </div>
        </div>
      </main>
    </div>
  );
}
