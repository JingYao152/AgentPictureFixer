import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useThemeSync } from "../../../features/theme/useThemeSync";
import { usePreferencesStore } from "../../../stores/usePreferencesStore";
import { ThemeToggle } from "../ThemeToggle";

function Harness() {
  useThemeSync();
  return <ThemeToggle />;
}

describe("ThemeToggle", () => {
  beforeEach(() => {
    localStorage.clear();
    usePreferencesStore.setState({ theme: "system" });
  });

  afterEach(() => {
    cleanup();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.style.colorScheme = "";
  });

  it("marks the active appearance", () => {
    render(<Harness />);

    expect(
      screen.getByRole("button", { name: "System appearance" }).getAttribute("aria-pressed"),
    ).toBe("true");
  });

  it("applies an explicit appearance to the document", () => {
    render(<Harness />);

    fireEvent.click(screen.getByRole("button", { name: "Light appearance" }));

    expect(usePreferencesStore.getState().theme).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
