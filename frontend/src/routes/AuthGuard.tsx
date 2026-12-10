import { useTranslation } from "react-i18next";
import { Navigate, Outlet, useLocation } from "react-router";
import { FullScreenLoader } from "../components/ui/FullScreenLoader";
import { useCurrentUser } from "../hooks/useCurrentUser";

export function AuthGuard() {
  const location = useLocation();
  const { t } = useTranslation();

  const { data: user, isLoading, isError } = useCurrentUser();

  if (isLoading) {
    return <FullScreenLoader label={t("app.name")} />;
  }

  if (isError || !user) {
    const redirectParam = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?redirect=${redirectParam}`} replace />;
  }

  return <Outlet />;
}
