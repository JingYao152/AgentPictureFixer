import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiTokenResponse, ProviderSettingsResponse } from "../../../api/generated/types.gen";
import { SettingsPage } from "../SettingsPage";

const sdk = vi.hoisted(() => ({
  getMe: vi.fn(),
  listSsoProviders: vi.fn(),
  updateMe: vi.fn(),
  logout: vi.fn(),
  getProviderSettings: vi.fn(),
  putProviderSettings: vi.fn(),
  testProviderSettings: vi.fn(),
  listTokens: vi.fn(),
  createToken: vi.fn(),
  revokeToken: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  getMeApiAuthMeGet: sdk.getMe,
  listSsoProvidersApiAuthSsoProvidersGet: sdk.listSsoProviders,
  updateMeApiAuthMePatch: sdk.updateMe,
  logoutApiAuthLogoutPost: sdk.logout,
  getProviderSettingsApiProvidersSettingsGet: sdk.getProviderSettings,
  putProviderSettingsApiProvidersSettingsPut: sdk.putProviderSettings,
  testProviderSettingsApiProvidersSettingsTestPost: sdk.testProviderSettings,
  listAccessTokensApiAuthTokensGet: sdk.listTokens,
  createPersonalAccessTokenApiAuthTokensPost: sdk.createToken,
  revokeAccessTokenApiAuthTokensTokenIdDelete: sdk.revokeToken,
}));

const USER = {
  id: "user-1",
  email: "studio@example.com",
  display_name: "Studio",
  avatar_url: null,
  email_verified: true,
  created_at: "2026-01-01T00:00:00Z",
  last_login_at: null,
};

const PROVIDER_SETTINGS: ProviderSettingsResponse = {
  profile: "budget",
  updated_at: null,
  providers: [
    {
      provider: "dashscope",
      has_key: true,
      masked_key: "sk-****1234",
      source: "user",
      model: "qwen-image-2.0",
    },
    {
      provider: "fal",
      has_key: false,
      masked_key: null,
      source: "none",
      model: "fal-ai/birefnet",
    },
    {
      provider: "nvidia",
      has_key: false,
      masked_key: null,
      source: "none",
      model: "black-forest-labs/flux.1-dev",
    },
    {
      provider: "openai",
      has_key: false,
      masked_key: null,
      source: "none",
      model: "gpt-image-1",
    },
  ],
};

const TOKEN: ApiTokenResponse = {
  id: "token-1",
  name: "Claude Code",
  token_prefix: "ast12345",
  created_at: "2026-01-01T00:00:00Z",
  last_used_at: null,
  revoked_at: null,
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <SettingsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SettingsPage BYOK and MCP panels", () => {
  beforeEach(() => {
    sdk.getMe.mockResolvedValue({ data: USER });
    sdk.listSsoProviders.mockResolvedValue({ data: { providers: [] } });
    sdk.getProviderSettings.mockResolvedValue({ data: PROVIDER_SETTINGS });
    sdk.putProviderSettings.mockResolvedValue({ data: PROVIDER_SETTINGS });
    sdk.testProviderSettings.mockResolvedValue({
      data: {
        provider: "dashscope",
        configured: true,
        reachable: true,
        status_code: 200,
        detail: "HTTP 200",
      },
    });
    sdk.listTokens.mockResolvedValue({ data: [TOKEN] });
    sdk.createToken.mockResolvedValue({
      data: { ...TOKEN, id: "token-2", token: "ast_plaintext_token" },
    });
    sdk.revokeToken.mockResolvedValue({ data: { message: "revoked" } });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders masked provider keys and active MCP tokens", async () => {
    renderPage();

    expect(await screen.findByText("sk-****1234")).toBeTruthy();
    expect(screen.getByText("User key")).toBeTruthy();
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("budget");
    expect(screen.getByText("Claude Code")).toBeTruthy();
    expect(screen.getByText("ast12345…")).toBeTruthy();
  });

  it("saves a new provider key and tests connectivity", async () => {
    renderPage();

    const keyInput = await screen.findByLabelText("DashScope Paste API key");
    fireEvent.change(keyInput, { target: { value: "sk-new-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save providers" }));

    await waitFor(() =>
      expect(sdk.putProviderSettings).toHaveBeenCalledWith({
        body: {
          profile: "budget",
          providers: { dashscope: { api_key: "sk-new-key" } },
        },
      }),
    );
    expect(await screen.findByText("Provider settings saved.")).toBeTruthy();

    fireEvent.click(screen.getAllByRole("button", { name: "Test" })[0]);
    await waitFor(() =>
      expect(sdk.testProviderSettings).toHaveBeenCalledWith({
        body: { provider: "dashscope" },
      }),
    );
    expect(await screen.findByText(/Reachable/)).toBeTruthy();
  });

  it("creates a token once and revokes an existing token", async () => {
    renderPage();

    const nameInput = await screen.findByLabelText("Token name");
    fireEvent.change(nameInput, { target: { value: "Cursor" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));

    await waitFor(() =>
      expect(sdk.createToken).toHaveBeenCalledWith({
        body: { name: "Cursor" },
      }),
    );
    expect(await screen.findByDisplayValue("ast_plaintext_token")).toBeTruthy();
    expect(screen.getByText(/"Authorization": "Bearer ast_plaintext_token"/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() =>
      expect(sdk.revokeToken).toHaveBeenCalledWith({
        path: { token_id: "token-1" },
      }),
    );
  });
});
