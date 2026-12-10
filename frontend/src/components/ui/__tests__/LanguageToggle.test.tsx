import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { usePreferencesStore } from "../../../stores/usePreferencesStore";
import { LanguageToggle } from "../LanguageToggle";

describe("LanguageToggle", () => {
  beforeEach(() => {
    localStorage.clear();
    usePreferencesStore.setState({ language: "en" });
  });

  afterEach(() => {
    cleanup();
  });

  it("marks the active language", () => {
    render(<LanguageToggle />);

    expect(screen.getByRole("button", { name: "English" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
  });

  it("switches the stored language", () => {
    render(<LanguageToggle />);

    fireEvent.click(screen.getByRole("button", { name: "中文" }));

    expect(usePreferencesStore.getState().language).toBe("zh-CN");
  });
});
