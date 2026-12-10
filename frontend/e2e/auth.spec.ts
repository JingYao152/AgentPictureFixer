import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("\n"));
});

test("redirects anonymous users to login", async ({ page }) => {
  await page.goto("/workspace");
  await expect(page).toHaveURL(/\/login/);
});

test("registers, signs out, and signs back in", async ({ page }) => {
  const credentials = await registerViaUi(page);

  await page.getByRole("button", { name: "Sign Out" }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.getByPlaceholder("name@example.com").fill(credentials.email);
  await page.getByPlaceholder("••••••••").fill(credentials.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/workspace/, { timeout: 20_000 });
});
