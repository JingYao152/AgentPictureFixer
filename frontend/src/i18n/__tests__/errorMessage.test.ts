import { afterEach, describe, expect, it } from "vitest";
import { resolveErrorMessage } from "../errorMessage";
import i18n from "../index";

describe("resolveErrorMessage", () => {
  afterEach(() => {
    void i18n.changeLanguage("en");
  });

  it("renders a known code in the active locale with its parameters", async () => {
    await i18n.changeLanguage("zh-CN");

    const message = resolveErrorMessage({
      error_code: "otp.invalid",
      detail: "Invalid verification code. 2 attempt(s) remaining.",
      params: { remaining: 2 },
    });

    expect(message).toBe("验证码不正确，还可尝试 2 次。");
  });

  it("falls back to the server detail for an unknown code", () => {
    const message = resolveErrorMessage({
      error_code: "brand.new_failure",
      detail: "Something the client does not know about",
      params: {},
    });

    expect(message).toBe("Something the client does not know about");
  });

  it("falls back to the generic message without a payload", () => {
    expect(resolveErrorMessage(new Error("network down"))).toBe(
      "Something went wrong. Please try again.",
    );
  });
});
