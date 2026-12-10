import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { AuthPage } from "../AuthPage";

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  getDemoStatus: vi.fn(),
  loginDemo: vi.fn(),
  listSso: vi.fn(),
}));

vi.mock("react-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router")>();
  return {
    ...actual,
    useNavigate: () => mocks.navigate,
  };
});

vi.mock("../../../api/generated/sdk.gen", () => ({
  getDemoLoginStatusApiAuthDemoStatusGet: mocks.getDemoStatus,
  loginDemoApiAuthDemoLoginPost: mocks.loginDemo,
  listSsoProvidersApiAuthSsoProvidersGet: mocks.listSso,
  loginApiAuthLoginPost: vi.fn(),
  loginWithOtpApiAuthLoginOtpPost: vi.fn(),
  registerApiAuthRegisterPost: vi.fn(),
  resetPasswordApiAuthPasswordResetPost: vi.fn(),
  sendVerificationCodeApiAuthSendCodePost: vi.fn(),
}));

function renderAuthPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/login"]}>
        <AuthPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AuthPage opt-in demo login", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("hides the demo sign-in button when demo login is disabled", async () => {
    mocks.getDemoStatus.mockResolvedValue({ data: { enabled: false } });
    mocks.listSso.mockResolvedValue({ data: { providers: [] } });

    renderAuthPage();

    await waitFor(() => expect(mocks.getDemoStatus).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("button", { name: i18n.t("auth.demoLogin") })).toBeNull();
  });

  it("renders the demo button when enabled and navigates to workspace on click", async () => {
    mocks.getDemoStatus.mockResolvedValue({ data: { enabled: true } });
    mocks.listSso.mockResolvedValue({ data: { providers: [] } });
    mocks.loginDemo.mockResolvedValue({
      data: { id: "demo-1", email: "demo@studio.local", display_name: "Studio Demo" },
    });

    renderAuthPage();

    const demoBtn = await screen.findByRole("button", { name: i18n.t("auth.demoLogin") });
    fireEvent.click(demoBtn);

    await waitFor(() => {
      expect(mocks.loginDemo).toHaveBeenCalledTimes(1);
      expect(mocks.navigate).toHaveBeenCalledWith("/workspace", { replace: true });
    });
  });
});
