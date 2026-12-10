import "./styles/apple-theme.css";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { useThemeSync } from "./features/theme/useThemeSync";
import { useI18nSync } from "./i18n/useI18nSync";
import { AuthPage } from "./pages/auth/AuthPage";
import { BatchStudioPage } from "./pages/batch/BatchStudioPage";
import { StudioEditorPage } from "./pages/editor/StudioEditorPage";
import { SettingsPage } from "./pages/settings/SettingsPage";
import { UsageDashboardPage } from "./pages/usage/UsageDashboardPage";
import { WorkspacePage } from "./pages/workspace/WorkspacePage";
import { AuthGuard } from "./routes/AuthGuard";
import { GuestGuard } from "./routes/GuestGuard";

export const DEFAULT_QUERY_OPTIONS = {
  staleTime: 30_000,
  refetchOnWindowFocus: false,
  retry: 1,
} as const;

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { ...DEFAULT_QUERY_OPTIONS },
  },
});

export function App() {
  useThemeSync();
  useI18nSync();

  return (
    <MotionConfig reducedMotion="user">
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <Routes>
            {/* Guest routes: unauthenticated users only */}
            <Route element={<GuestGuard />}>
              <Route path="/login" element={<AuthPage />} />
              <Route path="/register" element={<AuthPage />} />
              <Route path="/reset-password" element={<AuthPage />} />
            </Route>

            {/* Protected routes: authenticated users only */}
            <Route element={<AuthGuard />}>
              <Route path="/workspace" element={<WorkspacePage />} />
              <Route path="/batch" element={<BatchStudioPage />} />
              <Route path="/usage" element={<UsageDashboardPage />} />
              <Route path="/editor/:sessionId" element={<StudioEditorPage />} />
              <Route path="/settings" element={<SettingsPage />} />
            </Route>

            {/* Default redirect to workspace (which triggers AuthGuard if not logged in) */}
            <Route path="/" element={<Navigate to="/workspace" replace />} />

            {/* Fallback route */}
            <Route path="*" element={<Navigate to="/workspace" replace />} />
          </Routes>
        </BrowserRouter>
      </QueryClientProvider>
    </MotionConfig>
  );
}

export default App;
