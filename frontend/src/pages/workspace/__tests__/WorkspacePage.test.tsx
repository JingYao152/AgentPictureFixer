import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { WorkspacePage } from "../WorkspacePage";

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  listSessions: vi.fn(),
  uploadAsset: vi.fn(),
  createSession: vi.fn(),
  generateCandidates: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("react-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router")>();
  return {
    ...actual,
    useNavigate: () => mocks.navigate,
  };
});

vi.mock("../../../api/generated/sdk.gen", () => ({
  listSessionsApiSessionsGet: mocks.listSessions,
  listMarketingTemplatesApiMarketingTemplatesGet: vi
    .fn()
    .mockResolvedValue({ data: { templates: [] } }),
  uploadAssetApiAssetsUploadPost: mocks.uploadAsset,
  createSessionApiSessionsPost: mocks.createSession,
  generateCandidatesApiSessionsSessionIdGeneratePost: mocks.generateCandidates,
  logoutApiAuthLogoutPost: mocks.logout,
}));

vi.mock("../../../hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ data: { id: "u1", email: "user@example.com", display_name: "Tester" } }),
}));

function renderWorkspace() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <WorkspacePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WorkspacePage showcase samples", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    mocks.listSessions.mockResolvedValue({ data: [] });
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
    vi.clearAllMocks();
  });

  it("uploads a sample image, creates a session, and navigates to the editor", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(["jpg-bytes"], { type: "image/jpeg" }),
    }) as typeof fetch;
    mocks.uploadAsset.mockResolvedValue({
      data: { id: "asset-sample-1", width: 1280, height: 960 },
    });
    mocks.createSession.mockResolvedValue({
      data: { id: "session-sample-1" },
    });

    renderWorkspace();

    const sampleBtn = screen.getByRole("button", { name: i18n.t("workspace.samples.portrait") });
    fireEvent.click(sampleBtn);

    await waitFor(() => {
      expect(mocks.uploadAsset).toHaveBeenCalledTimes(1);
      expect(mocks.createSession).toHaveBeenCalledWith({
        body: {
          title: i18n.t("workspace.samples.portrait"),
          source_asset_id: "asset-sample-1",
          canvas_width: 1280,
          canvas_height: 960,
        },
      });
      expect(mocks.navigate).toHaveBeenCalledWith("/editor/session-sample-1");
    });
  });

  it("surfaces a localized error and restores buttons if sample launch fails", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false }) as typeof fetch;

    renderWorkspace();

    const sampleBtn = screen.getByRole("button", {
      name: i18n.t("workspace.samples.product"),
    }) as HTMLButtonElement;
    fireEvent.click(sampleBtn);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(i18n.t("workspace.samples.launchFailed"));
    expect(sampleBtn.disabled).toBe(false);
  });
});
