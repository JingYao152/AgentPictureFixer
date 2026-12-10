import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { type ShowcaseSampleItem, WorkspaceShowcaseSection } from "../WorkspaceShowcaseSection";

interface ExtendedShowcaseSample extends ShowcaseSampleItem {
  presetPrompt: string;
}

const SAMPLES: readonly ExtendedShowcaseSample[] = [
  {
    id: "sample-1",
    imageUrl: "/samples/1.jpg",
    titleKey: "workspace.samples.portrait",
    presetPrompt: "soft studio key light",
  },
  {
    id: "sample-2",
    imageUrl: "/samples/2.jpg",
    titleKey: "workspace.samples.product",
    presetPrompt: "clean marble pedestal",
  },
];

describe("WorkspaceShowcaseSection", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("passes the exact generic sample item to onLaunchSample without secondary lookup", () => {
    const onLaunchSample = vi.fn<(sample: ExtendedShowcaseSample) => void>();

    render(
      <WorkspaceShowcaseSection
        samples={SAMPLES}
        launchingSampleId={null}
        sampleError={null}
        onLaunchSample={onLaunchSample}
      />,
    );

    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(2);

    fireEvent.click(buttons[1] as HTMLButtonElement);
    expect(onLaunchSample).toHaveBeenCalledTimes(1);
    expect(onLaunchSample).toHaveBeenCalledWith(SAMPLES[1]);
    expect(onLaunchSample.mock.calls[0]?.[0].presetPrompt).toBe("clean marble pedestal");
  });

  it("disables cards while launching and renders sampleError alert", () => {
    render(
      <WorkspaceShowcaseSection
        samples={SAMPLES}
        launchingSampleId="sample-1"
        sampleError="Network error"
        onLaunchSample={vi.fn()}
      />,
    );

    expect(screen.getByRole("alert").textContent).toBe("Network error");
    for (const btn of screen.getAllByRole("button")) {
      expect((btn as HTMLButtonElement).disabled).toBe(true);
    }
  });
});
