import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OtpInput } from "../OtpInput";

describe("OtpInput Component", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders 6 digit input boxes", () => {
    const handleChange = vi.fn();
    render(<OtpInput value="" onChange={handleChange} />);

    const inputs = screen.getAllByRole("textbox");
    expect(inputs).toHaveLength(6);
  });

  it("handles input digit and calls onChange", () => {
    const handleChange = vi.fn();
    render(<OtpInput value="12" onChange={handleChange} />);

    const inputs = screen.getAllByRole("textbox");
    fireEvent.change(inputs[2], { target: { value: "3" } });

    expect(handleChange).toHaveBeenCalledWith("123");
  });

  it("handles backspace deletion", () => {
    const handleChange = vi.fn();
    render(<OtpInput value="123" onChange={handleChange} />);

    const inputs = screen.getAllByRole("textbox");
    fireEvent.keyDown(inputs[2], { key: "Backspace" });

    expect(handleChange).toHaveBeenCalledWith("12");
  });
});
