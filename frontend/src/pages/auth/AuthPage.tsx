import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router";
import {
  getDemoLoginStatusApiAuthDemoStatusGet,
  loginApiAuthLoginPost,
  loginDemoApiAuthDemoLoginPost,
  loginWithOtpApiAuthLoginOtpPost,
  registerApiAuthRegisterPost,
  resetPasswordApiAuthPasswordResetPost,
  sendVerificationCodeApiAuthSendCodePost,
} from "../../api/generated/sdk.gen";
import type { DemoLoginStatusResponse, SendOtpResponse } from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";
import { OtpInput } from "./OtpInput";
import { SSOButtons } from "./SSOButtons";

type AuthMode = "password" | "otp" | "register" | "reset";

export function AuthPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();

  const redirectTo = searchParams.get("redirect") || "/workspace";
  const initialMode = (searchParams.get("mode") as AuthMode) || "password";

  const [mode, setMode] = useState<AuthMode>(initialMode);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [countdown, setCountdown] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  useEffect(() => {
    if (countdown <= 0) return;
    const timer = setInterval(() => {
      setCountdown((prev) => prev - 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [countdown]);

  const sendCodeMutation = useMutation({
    mutationFn: async (purpose: "register" | "login" | "reset_password") => {
      if (!email.trim()) {
        throw new Error(t("auth.enterEmailFirst"));
      }
      const res = await sendVerificationCodeApiAuthSendCodePost({
        body: { email: email.trim(), purpose },
      });
      if (res.error) {
        throw res.error;
      }
      return res.data;
    },
    onSuccess: (data) => {
      const otpData = data as unknown as SendOtpResponse | undefined;
      setSuccessMessage(otpData?.message || t("auth.codeSent"));
      setErrorMessage(null);
      setCountdown(otpData?.cooldown_seconds || 60);
    },
    onError: (err: unknown) => {
      setErrorMessage(resolveErrorMessage(err, "auth.sendCodeFailed"));
      setSuccessMessage(null);
    },
  });

  const handleSendCode = () => {
    setErrorMessage(null);
    setSuccessMessage(null);
    const purpose =
      mode === "register" ? "register" : mode === "reset" ? "reset_password" : "login";
    sendCodeMutation.mutate(purpose);
  };

  const handleAuthSuccess = async () => {
    await queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
    navigate(redirectTo, { replace: true });
  };

  const demoStatusQuery = useQuery<DemoLoginStatusResponse>({
    queryKey: ["auth", "demo-status"],
    queryFn: async () => {
      const res = await getDemoLoginStatusApiAuthDemoStatusGet();
      return (res.data as DemoLoginStatusResponse | undefined) ?? { enabled: false };
    },
    retry: false,
    staleTime: 60_000,
  });

  const demoLoginMutation = useMutation({
    mutationFn: async () => {
      const res = await loginDemoApiAuthDemoLoginPost();
      if (res.error) {
        throw res.error;
      }
      return res.data;
    },
    onSuccess: async () => {
      await handleAuthSuccess();
    },
    onError: (err: unknown) => {
      setErrorMessage(resolveErrorMessage(err, "auth.demoLoginFailed"));
    },
  });

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    setSuccessMessage(null);

    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail) {
      setErrorMessage(t("auth.emailRequired"));
      return;
    }

    try {
      if (mode === "password") {
        if (!password) {
          setErrorMessage(t("auth.passwordRequired"));
          return;
        }
        const res = await loginApiAuthLoginPost({
          body: { email: cleanEmail, password },
        });
        if (res.error) {
          throw res.error;
        }
        await handleAuthSuccess();
      } else if (mode === "otp") {
        if (otpCode.length !== 6) {
          setErrorMessage(t("auth.codeIncomplete"));
          return;
        }
        const res = await loginWithOtpApiAuthLoginOtpPost({
          body: { email: cleanEmail, otp_code: otpCode },
        });
        if (res.error) {
          throw res.error;
        }
        await handleAuthSuccess();
      } else if (mode === "register") {
        if (!password || password.length < 6) {
          setErrorMessage(t("auth.passwordTooShort"));
          return;
        }
        const res = await registerApiAuthRegisterPost({
          body: {
            email: cleanEmail,
            password,
            display_name: displayName.trim() || undefined,
            otp_code: otpCode.length === 6 ? otpCode : undefined,
          },
        });
        if (res.error) {
          throw res.error;
        }
        await handleAuthSuccess();
      } else if (mode === "reset") {
        if (otpCode.length !== 6) {
          setErrorMessage(t("auth.codeRequired"));
          return;
        }
        if (!password || password.length < 6) {
          setErrorMessage(t("auth.newPasswordTooShort"));
          return;
        }
        const res = await resetPasswordApiAuthPasswordResetPost({
          body: {
            email: cleanEmail,
            otp_code: otpCode,
            new_password: password,
          },
        });
        if (res.error) {
          throw res.error;
        }
        setSuccessMessage(t("auth.resetSuccess"));
        setMode("password");
        setPassword("");
        setOtpCode("");
      }
    } catch (err: unknown) {
      setErrorMessage(resolveErrorMessage(err, "auth.authFailed"));
    }
  };

  return (
    <div className="flex min-h-screen w-screen items-center justify-center bg-[var(--color-canvas-bg)] p-4 text-[var(--color-text-primary)]">
      {/* Background radial glow */}
      <div className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute top-1/2 left-1/2 h-[600px] w-[600px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-gradient-to-tr from-[var(--color-accent-blue)]/15 to-purple-600/10 blur-3xl" />
      </div>

      <div className="relative z-10 w-full max-w-md rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)]/80 p-8 shadow-2xl backdrop-blur-2xl">
        {/* Header */}
        <div className="mb-6 flex flex-col items-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--color-accent-blue)] to-[var(--color-accent-indigo)] shadow-lg">
            <span className="text-xl font-bold tracking-tight text-[var(--color-text-primary)]">
              ⌘
            </span>
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-[var(--color-text-primary)]">
            {t("app.name")}
          </h1>
        </div>

        {/* Mode Segmented Control */}
        <div className="mb-6 grid grid-cols-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-1 text-xs font-medium">
          <button
            type="button"
            onClick={() => {
              setMode("password");
              setErrorMessage(null);
            }}
            className={`rounded-lg py-2 transition-all ${
              mode === "password"
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm font-semibold"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
            }`}
          >
            {t("auth.passwordTab")}
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("otp");
              setErrorMessage(null);
            }}
            className={`rounded-lg py-2 transition-all ${
              mode === "otp"
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm font-semibold"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
            }`}
          >
            {t("auth.emailCodeTab")}
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setErrorMessage(null);
            }}
            className={`rounded-lg py-2 transition-all ${
              mode === "register"
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm font-semibold"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
            }`}
          >
            {t("auth.registerTab")}
          </button>
        </div>

        {/* Alert Messages */}
        {errorMessage && (
          <div className="mb-4 rounded-xl border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] p-3 text-xs text-[var(--color-danger-text)]">
            {errorMessage}
          </div>
        )}
        {successMessage && (
          <div className="mb-4 rounded-xl border border-[var(--color-success-border)] bg-[var(--color-success-surface)] p-3 text-xs text-[var(--color-success-text)]">
            {successMessage}
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <div>
            <label
              htmlFor="auth-email"
              className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
            >
              {t("auth.emailLabel")}
            </label>
            <input
              id="auth-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder={t("auth.emailPlaceholder")}
              className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
            />
          </div>

          {mode === "register" && (
            <div>
              <label
                htmlFor="auth-displayName"
                className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]"
              >
                {t("auth.displayNameOptional")}
              </label>
              <input
                id="auth-displayName"
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder={t("auth.displayNamePlaceholder")}
                className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
              />
            </div>
          )}

          {(mode === "password" || mode === "register" || mode === "reset") && (
            <div>
              <div className="mb-1 flex items-center justify-between">
                <label
                  htmlFor="auth-password"
                  className="block text-xs font-medium text-[var(--color-text-secondary)]"
                >
                  {mode === "reset" ? t("auth.newPasswordLabel") : t("auth.passwordLabel")}
                </label>
                {mode === "password" && (
                  <button
                    type="button"
                    onClick={() => {
                      setMode("reset");
                      setErrorMessage(null);
                    }}
                    className="text-xs text-[var(--color-accent-blue)] hover:underline"
                  >
                    {t("auth.forgotPassword")}
                  </button>
                )}
              </div>
              <input
                id="auth-password"
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3.5 text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] transition-all focus:border-[var(--color-accent-blue)] focus:bg-[var(--color-surface-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--color-accent-blue)]/30"
              />
            </div>
          )}

          {(mode === "otp" || mode === "reset" || mode === "register") && (
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <span className="block text-xs font-medium text-[var(--color-text-secondary)]">
                  {mode === "register"
                    ? t("auth.verificationCodeOptional")
                    : t("auth.verificationCode")}
                </span>
                <button
                  type="button"
                  disabled={countdown > 0 || sendCodeMutation.isPending}
                  onClick={handleSendCode}
                  className="text-xs font-medium text-[var(--color-accent-blue)] hover:underline disabled:opacity-50"
                >
                  {countdown > 0
                    ? t("auth.resendIn", { count: countdown })
                    : sendCodeMutation.isPending
                      ? t("auth.sending")
                      : t("auth.sendCode")}
                </button>
              </div>
              <OtpInput value={otpCode} onChange={setOtpCode} />
            </div>
          )}

          <button
            type="submit"
            className="mt-2 flex h-11 w-full items-center justify-center rounded-xl bg-[var(--color-accent-blue)] text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg  transition-all hover:brightness-110 active:scale-[0.98]"
          >
            {mode === "password"
              ? t("auth.signInWithPassword")
              : mode === "otp"
                ? t("auth.signInWithCode")
                : mode === "register"
                  ? t("auth.createAccount")
                  : t("auth.resetPassword")}
          </button>
        </form>

        {/* Opt-in one-click demo account entry */}
        {demoStatusQuery.data?.enabled && (
          <div className="mt-4">
            <button
              type="button"
              disabled={demoLoginMutation.isPending}
              onClick={() => demoLoginMutation.mutate()}
              className="flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] text-xs font-semibold text-[var(--color-text-primary)] transition-all hover:border-[var(--color-accent-blue)]/50 hover:bg-[var(--color-surface-hover)] disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" />
              <span>
                {demoLoginMutation.isPending ? t("auth.demoLoggingIn") : t("auth.demoLogin")}
              </span>
            </button>
          </div>
        )}

        {/* SSO Providers */}
        <div className="mt-6">
          <SSOButtons redirectTo={redirectTo} />
        </div>
      </div>
    </div>
  );
}
