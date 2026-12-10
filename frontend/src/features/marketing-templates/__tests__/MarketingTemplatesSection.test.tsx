import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { MarketingTemplatesSection } from "../MarketingTemplatesSection";

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  listTemplates: vi.fn(),
  applyTemplate: vi.fn(),
  createTemplate: vi.fn(),
  updateTemplate: vi.fn(),
  deleteTemplate: vi.fn(),
}));

vi.mock("react-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router")>();
  return {
    ...actual,
    useNavigate: () => mocks.navigate,
  };
});

vi.mock("../../../api/generated/sdk.gen", () => ({
  listMarketingTemplatesApiMarketingTemplatesGet: mocks.listTemplates,
  applyMarketingTemplateApiMarketingTemplatesTemplateIdApplyPost: mocks.applyTemplate,
  createMarketingTemplateApiMarketingTemplatesPost: mocks.createTemplate,
  updateMarketingTemplateApiMarketingTemplatesTemplateIdPatch: mocks.updateTemplate,
  deleteMarketingTemplateApiMarketingTemplatesTemplateIdDelete: mocks.deleteTemplate,
}));

const SAMPLE_TEMPLATES = [
  {
    id: "ecommerce-hero-square",
    category: "ecommerce_hero",
    name_en: "Studio Hero Packshot",
    name_zh: "纯净棚拍主图",
    description_en: "Clean commercial studio lighting.",
    description_zh: "极简几何展台与柔光棚拍质感。",
    aspect_ratio: "1:1",
    canvas_width: 1080,
    canvas_height: 1080,
    prompt_template: "Studio shot of {subject}",
    default_subject_en: "ceramic mug",
    default_subject_zh: "陶瓷杯",
    recommended_tools: ["remove_background"],
    default_text_layers: [
      {
        name: "Headline",
        text_en: "NEW ARRIVAL",
        text_zh: "新品首发",
        x: 72,
        y: 72,
        font_size: 56,
        font_family: "Inter",
        font_color: "#FFFFFF",
      },
    ],
    accent_gradient: "linear-gradient(135deg, #1d4ed8 0%, #0f172a 100%)",
  },
];

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <MarketingTemplatesSection />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("MarketingTemplatesSection", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
    mocks.navigate.mockReset();
    mocks.listTemplates.mockReset();
    mocks.applyTemplate.mockReset();
    mocks.createTemplate.mockReset();
    mocks.updateTemplate.mockReset();
    mocks.deleteTemplate.mockReset();
    mocks.listTemplates.mockResolvedValue({ data: { templates: SAMPLE_TEMPLATES } });
    mocks.createTemplate.mockResolvedValue({
      data: { ...SAMPLE_TEMPLATES[0], id: "custom-1", is_custom: true },
    });
    mocks.deleteTemplate.mockResolvedValue({ data: undefined });
    mocks.applyTemplate.mockResolvedValue({
      data: {
        session_id: "sess-123",
        template_id: "ecommerce-hero-square",
        tool_run_id: "run-456",
        resolved_prompt: "Studio shot of leather bag",
        canvas_width: 1080,
        canvas_height: 1080,
      },
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders templates, opens launch modal, and navigates to editor", async () => {
    renderSection();

    const card = await screen.findByText("Studio Hero Packshot");
    fireEvent.click(card);

    const textarea = await screen.findByLabelText("Product or subject description");
    fireEvent.change(textarea, { target: { value: "leather bag" } });

    const launchBtn = screen.getByRole("button", { name: "Generate & Open Editor" });
    fireEvent.click(launchBtn);

    await waitFor(() => {
      expect(mocks.applyTemplate).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { template_id: "ecommerce-hero-square" },
          body: expect.objectContaining({
            subject_prompt: "leather bag",
            include_text_overlay: true,
          }),
        }),
      );
      expect(mocks.navigate).toHaveBeenCalledWith("/editor/sess-123");
    });
  });

  it("creates a custom template and navigates to /batch from Run in Batch", async () => {
    renderSection();

    const newBtn = await screen.findByRole("button", { name: "New Template" });
    fireEvent.click(newBtn);

    const nameInput = await screen.findByLabelText("Template Name");
    fireEvent.change(nameInput, { target: { value: "My Marble Preset" } });

    const saveBtn = screen.getByRole("button", { name: "Save Template" });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(mocks.createTemplate).toHaveBeenCalledWith(
        expect.objectContaining({
          body: expect.objectContaining({ name: "My Marble Preset" }),
        }),
      );
    });

    const card = await screen.findByText("Studio Hero Packshot");
    fireEvent.click(card);
    const runBatchBtn = await screen.findByRole("button", { name: "Run in Batch" });
    fireEvent.click(runBatchBtn);
    expect(mocks.navigate).toHaveBeenCalledWith("/batch?templateId=ecommerce-hero-square");
  });
});
