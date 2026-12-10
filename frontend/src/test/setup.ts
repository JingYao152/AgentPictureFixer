import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import i18n from "../i18n";
import { installMatchMedia, resetMatchMedia } from "./matchMedia";

installMatchMedia();
void i18n.changeLanguage("en");

afterEach(() => {
  cleanup();
  resetMatchMedia();
  void i18n.changeLanguage("en");
});
