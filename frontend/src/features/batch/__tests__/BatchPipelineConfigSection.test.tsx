import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BrandKitResponse } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { BatchPipelineConfigSection } from "../BatchPipelineConfigSection";

const BRAND_KITS: BrandKitResponse[] = [
  {
    id: "kit-1",
    name: "Nordic Studio",
    description: "",
    logo_asset_id: "logo-1",
    palette: ["#111827"],
    primary_font: "Inter",
    style_prompt: "Nordic daylight",
    reference_asset_ids: [],
    created_at: "2026-11-30T00:00:00Z",
    updated_at: "2026-11-30T00:00:00Z",
  },
];

describe("BatchPipelineConfigSection brand kit binding", () => {
  afterEach(() => cleanup());

  it("renders Brand Kit selector, disables logo toggle until selected, and opens manager", () => {
    const onSelectBrandKit = vi.fn();
    const onToggleApplyBrandLogo = vi.fn();
    const onOpenBrandKitManager = vi.fn();

    const { rerender } = render(
      <BatchPipelineConfigSection
        isZh={false}
        marketingTemplates={[]}
        selectedTemplateId=""
        brandKits={BRAND_KITS}
        selectedBrandKitId=""
        applyBrandLogo={false}
        jobTitle="Batch 1"
        steps={[
          {
            key: "s1",
            step_type: "remove_background",
            prompt: "",
            preset_id: "japanese-fresh",
            aspect_ratio: "1:1",
            scale: 2,
          },
        ]}
        submitError={null}
        canStart
        isSubmitting={false}
        onSelectTemplate={vi.fn()}
        onSelectBrandKit={onSelectBrandKit}
        onToggleApplyBrandLogo={onToggleApplyBrandLogo}
        onOpenBrandKitManager={onOpenBrandKitManager}
        onJobTitleChange={vi.fn()}
        onAddStep={vi.fn()}
        onRemoveStep={vi.fn()}
        onUpdateStep={vi.fn()}
        onStartBatch={vi.fn()}
      />,
    );

    const logoCheckbox = screen.getByTestId("batch-apply-brand-logo") as HTMLInputElement;
    expect(logoCheckbox.disabled).toBe(true);

    fireEvent.change(screen.getByTestId("batch-brand-kit-select"), {
      target: { value: "kit-1" },
    });
    expect(onSelectBrandKit).toHaveBeenCalledWith("kit-1");

    fireEvent.click(screen.getByRole("button", { name: i18n.t("brandKit.manage") }));
    expect(onOpenBrandKitManager).toHaveBeenCalledTimes(1);

    rerender(
      <BatchPipelineConfigSection
        isZh={false}
        marketingTemplates={[]}
        selectedTemplateId=""
        brandKits={BRAND_KITS}
        selectedBrandKitId="kit-1"
        applyBrandLogo={false}
        jobTitle="Batch 1"
        steps={[
          {
            key: "s1",
            step_type: "remove_background",
            prompt: "",
            preset_id: "japanese-fresh",
            aspect_ratio: "1:1",
            scale: 2,
          },
        ]}
        submitError={null}
        canStart
        isSubmitting={false}
        onSelectTemplate={vi.fn()}
        onSelectBrandKit={onSelectBrandKit}
        onToggleApplyBrandLogo={onToggleApplyBrandLogo}
        onOpenBrandKitManager={onOpenBrandKitManager}
        onJobTitleChange={vi.fn()}
        onAddStep={vi.fn()}
        onRemoveStep={vi.fn()}
        onUpdateStep={vi.fn()}
        onStartBatch={vi.fn()}
      />,
    );

    const enabledCheckbox = screen.getByTestId("batch-apply-brand-logo") as HTMLInputElement;
    expect(enabledCheckbox.disabled).toBe(false);
    fireEvent.click(enabledCheckbox);
    expect(onToggleApplyBrandLogo).toHaveBeenCalledWith(true);
  });
});
