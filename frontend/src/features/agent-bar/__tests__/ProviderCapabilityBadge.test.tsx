import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { ProviderCapabilityBadge } from "../ProviderCapabilityBadge";

const sdk = vi.hoisted(() => ({ getCapabilities: vi.fn() }));

vi.mock("../../../api/generated/sdk.gen", () => ({
  getProviderCapabilitiesApiProvidersCapabilitiesGet: sdk.getCapabilities,
}));

function renderBadge() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ProviderCapabilityBadge />
    </QueryClientProvider>,
  );
}

describe("ProviderCapabilityBadge", () => {
  afterEach(() => {
    cleanup();
    sdk.getCapabilities.mockReset();
  });

  it("renders a compact non-fixed status pill and discloses static capability nouns on click", async () => {
    sdk.getCapabilities.mockResolvedValue({
      data: {
        mode: "hybrid",
        profile: "custom",
        tasks: [
          { task: "generate", providers: ["fal"], resolves_to_mock: false },
          { task: "remove_background", providers: [], resolves_to_mock: true },
          { task: "segment", providers: [], resolves_to_mock: true },
        ],
      },
    });

    const { container } = renderBadge();

    const trigger = await screen.findByRole("button", { name: i18n.t("provider.statusTrigger") });
    expect(container.firstElementChild?.className).not.toContain("fixed");
    expect(screen.queryByRole("region", { name: i18n.t("provider.statusTrigger") })).toBeNull();

    fireEvent.click(trigger);

    const mockLabel = i18n.t("editor.mockTasks", {
      tasks: [
        i18n.t("provider.capability.remove_background"),
        i18n.t("provider.capability.segment"),
      ].join(", "),
    });
    expect(screen.getByText(mockLabel)).toBeTruthy();
    expect(
      screen.getByText(
        i18n.t("editor.realTasks", {
          tasks: `${i18n.t("provider.capability.generate")} (fal)`,
        }),
      ),
    ).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: i18n.t("provider.statusTrigger") })).toBeNull(),
    );
  });

  it("uses static Chinese capability nouns without progressive suffixes", async () => {
    await i18n.changeLanguage("zh-CN");
    sdk.getCapabilities.mockResolvedValue({
      data: {
        mode: "hybrid",
        profile: "budget",
        tasks: [
          { task: "generate", providers: ["nvidia"], resolves_to_mock: false },
          { task: "segment", providers: [], resolves_to_mock: true },
          { task: "upscale", providers: [], resolves_to_mock: true },
        ],
      },
    });

    renderBadge();
    fireEvent.click(await screen.findByRole("button", { name: i18n.t("provider.statusTrigger") }));

    const panel = screen.getByRole("region", { name: i18n.t("provider.statusTrigger") });
    expect(panel.textContent).toContain("分割抠图");
    expect(panel.textContent).toContain("超分放大");
    expect(panel.textContent).toContain("图像生成");
    expect(panel.textContent).not.toContain("抠图中");
    expect(panel.textContent).not.toContain("放大中");
    expect(panel.textContent).not.toContain("生成中");
  });

  it("renders nothing while the report is unavailable", () => {
    sdk.getCapabilities.mockRejectedValue(new Error("offline"));
    const { container } = renderBadge();
    expect(container.textContent).toBe("");
  });
});
