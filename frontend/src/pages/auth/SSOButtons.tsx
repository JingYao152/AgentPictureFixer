import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  authorizeSsoApiAuthSsoProviderAuthorizeGet,
  listSsoProvidersApiAuthSsoProvidersGet,
} from "../../api/generated/sdk.gen";
import type { SsoAuthorizeResponse, SsoProvidersResponse } from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

interface SSOButtonsProps {
  redirectTo?: string;
}

export function SSOButtons({ redirectTo = "/workspace" }: SSOButtonsProps) {
  const [loadingProvider, setLoadingProvider] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const { t } = useTranslation();

  const { data: ssoData } = useQuery({
    queryKey: ["auth", "sso-providers"],
    queryFn: async () => {
      const res = await listSsoProvidersApiAuthSsoProvidersGet();
      if (res.error) throw res.error;
      return res.data;
    },
    staleTime: 60 * 1000,
  });

  const providers = (ssoData as unknown as SsoProvidersResponse | undefined)?.providers || [];
  if (providers.length === 0) {
    return null;
  }

  const handleSSOClick = async (provider: string) => {
    try {
      setLoadingProvider(provider);
      setErrorMsg(null);
      const res = await authorizeSsoApiAuthSsoProviderAuthorizeGet({
        path: { provider },
        query: { redirect_to: redirectTo },
      });
      const data = res.data as unknown as SsoAuthorizeResponse | undefined;
      if (res.error || !data?.authorize_url) {
        throw res.error ?? new Error(t("auth.ssoLinkFailed"));
      }
      window.location.href = data.authorize_url;
    } catch (err: unknown) {
      setErrorMsg(resolveErrorMessage(err, "auth.ssoInitFailed"));
      setLoadingProvider(null);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="h-px w-full bg-[var(--color-surface-hover)]" />

      {errorMsg && (
        <div className="text-center text-xs text-[var(--color-danger-text)]">{errorMsg}</div>
      )}

      <div className="flex flex-col gap-2">
        {providers.map((p) => {
          const isCurrentLoading = loadingProvider === p;
          const label =
            p === "google"
              ? t("auth.continueWithGoogle")
              : p === "github"
                ? t("auth.continueWithGitHub")
                : t("auth.enterpriseSso");

          return (
            <button
              key={p}
              type="button"
              disabled={loadingProvider !== null}
              onClick={() => handleSSOClick(p)}
              className="flex h-11 w-full items-center justify-center gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] text-sm font-medium text-[var(--color-text-primary)] transition-all hover:bg-[var(--color-surface-hover)] hover:border-[var(--color-border)] active:scale-[0.98] disabled:opacity-50"
            >
              {isCurrentLoading ? (
                <div className="h-4 w-4 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-text-primary)]" />
              ) : (
                <span className="capitalize">{label}</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
