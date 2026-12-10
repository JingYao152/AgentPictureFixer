import type { ParseKeys } from "i18next";
import i18n from "./index";

interface ApiErrorBody {
  detail?: unknown;
  error_code?: unknown;
  params?: Record<string, unknown>;
}

const asBody = (error: unknown): ApiErrorBody | null =>
  typeof error === "object" && error !== null ? (error as ApiErrorBody) : null;

/**
 * Resolves an API failure to human-readable text.
 *
 * A known `error_code` renders the localized message for that code with its
 * parameters. An unknown code falls back to the server's English `detail`, and
 * a failure without a payload falls back to `fallbackKey`.
 */
export function resolveErrorMessage(
  error: unknown,
  fallbackKey: ParseKeys = "errors.generic",
): string {
  const body = asBody(error);

  if (typeof body?.error_code === "string") {
    const key = `errors.${body.error_code}`;
    if (i18n.exists(key)) {
      return i18n.t(key as ParseKeys, body.params ?? {});
    }
  }

  if (typeof body?.detail === "string" && body.detail.length > 0) {
    return body.detail;
  }

  return i18n.t(fallbackKey);
}
