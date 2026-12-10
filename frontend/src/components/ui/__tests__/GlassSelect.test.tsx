import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GlassSelect } from "../GlassSelect";

const OPTIONS = [
  { value: "normal", label: "Normal" },
  { value: "multiply", label: "Multiply" },
  { value: "screen", label: "Screen" },
] as const;

describe("GlassSelect", () => {
  afterEach(() => {
    cleanup();
  });

  it("opens listbox and selects an option by click", async () => {
    const onChange = vi.fn();
    render(
      <GlassSelect ariaLabel="Blend mode" value="normal" options={OPTIONS} onChange={onChange} />,
    );

    const trigger = screen.getByRole("combobox", { name: "Blend mode" });
    expect(trigger.textContent).toContain("Normal");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");

    const multiplyOption = screen.getByRole("option", { name: "Multiply" });
    fireEvent.click(multiplyOption);

    expect(onChange).toHaveBeenCalledWith("multiply");
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  });

  it("supports keyboard navigation and Escape dismissal", async () => {
    const onChange = vi.fn();
    render(
      <GlassSelect ariaLabel="Blend mode" value="normal" options={OPTIONS} onChange={onChange} />,
    );

    const trigger = screen.getByRole("combobox", { name: "Blend mode" });
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    expect(screen.getByRole("listbox", { name: "Blend mode" })).toBeTruthy();

    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    fireEvent.keyDown(trigger, { key: "Enter" });
    expect(onChange).toHaveBeenCalledWith("multiply");

    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    expect(screen.getByRole("listbox")).toBeTruthy();
    fireEvent.keyDown(trigger, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  });

  it("renders a custom displayLabel when value is outside preset options", () => {
    render(
      <GlassSelect
        ariaLabel="Zoom preset"
        value="custom"
        displayLabel="73%"
        options={[
          { value: "fit", label: "Fit" },
          { value: "1.0", label: "100%" },
        ]}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("combobox", { name: "Zoom preset" }).textContent).toContain("73%");
  });
});
