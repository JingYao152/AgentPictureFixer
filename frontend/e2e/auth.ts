import type { Page } from "playwright/test";
import { expect } from "playwright/test";

export interface Credentials {
  email: string;
  password: string;
}

export async function registerViaUi(page: Page): Promise<Credentials> {
  const email = `playwright-${Date.now()}-${Math.random().toString(16).slice(2)}@example.test`;
  const password = "{{SECRET_ykpeb4bq}}";

  await page.goto("/register");
  await page.getByRole("button", { name: /^(Register|注册)$/ }).click();
  await page.getByPlaceholder("name@example.com").fill(email);
  await page.getByPlaceholder("••••••••").fill(password);
  await page.getByRole("button", { name: /^(Create Account|创建账号)$/ }).click();
  await expect(page).toHaveURL(/\/workspace/, { timeout: 20_000 });

  return { email, password };
}
