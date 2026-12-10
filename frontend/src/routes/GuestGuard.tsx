import { useTranslation } from "react-i18next";
import { Navigate, Outlet, useSearchParams } from "react-router";
import { FullScreenLoader } from "../components/ui/FullScreenLoader";
import { useCurrentUser } from "../hooks/useCurrentUser";

export function GuestGuard() {
  const [searchParams] = useSearchParams();
  const { t } = useTranslation();
  const redirectTo = searchParams.get("redirect") || "/workspace";

  const { data: user, isLoading } = useCurrentUser();

  if (isLoading) {
    return <FullScreenLoader label={t("app.name")} />;
  }

  if (user) {
    return <Navigate to={redirectTo} replace />;
  }

  return <Outlet />;
}
