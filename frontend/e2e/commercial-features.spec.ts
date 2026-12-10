import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

// Minimal valid 2x2 RGBA PNG buffer for batch upload E2E.
const TINY_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEklEQVR42mP8z8BQz0AEwDiAAQ3IAf9U9X1qAAAAAElFTkSuQmCC";

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("; "));
});

test("marketing template launch, batch processing ZIP export, and usage dashboard", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    localStorage.setItem(
      "studio.preferences",
      JSON.stringify({ state: { language: "zh-CN", theme: "dark" }, version: 0 }),
    );
  });

  await registerViaUi(page);

  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });

  // 1. Marketing Templates section on Workspace -> filter & launch into editor
  const marketingSection = page.getByRole("region", { name: /营销场景模板|Marketing/ });
  await expect(marketingSection).toBeVisible({ timeout: 15_000 });

  const launchButtons = marketingSection.getByRole("button", { name: /使用模板|Use Template/ });
  await expect(launchButtons.first()).toBeVisible();
  await launchButtons.first().click();

  const modalDialog = page.getByRole("dialog");
  await expect(modalDialog).toBeVisible();
  const subjectInput = modalDialog.locator("input, textarea").first();
  await subjectInput.fill("Minimalist ceramic skincare bottle");
  await modalDialog
    .getByRole("button", { name: /生成并进入编辑器|Generate & Open Editor/ })
    .click();

  await expect(page).toHaveURL(/\/editor\//, { timeout: 20_000 });
  await expect(page.getByRole("status", { name: /已保存|Saved/ })).toBeVisible({ timeout: 15_000 });

  // Return to Workspace to test /batch and /usage navigation
  await page.goto("/workspace");
  await expect(page).toHaveURL(/\/workspace/);

  // 2. Navigate to Batch Studio (/batch), upload 2 images, run pipeline, and export ZIP
  await page.getByRole("link", { name: /批量修图|Batch Studio/ }).click();
  await expect(page).toHaveURL(/\/batch/);

  const fileInput = page.locator('input[type="file"][multiple]');
  const pngBuffer = Buffer.from(TINY_PNG_BASE64, "base64");
  await fileInput.setInputFiles([
    { name: "batch-a.png", mimeType: "image/png", buffer: pngBuffer },
    { name: "batch-b.png", mimeType: "image/png", buffer: pngBuffer },
  ]);

  await expect(page.getByText(/已选 2 \/ 20 张|2 \/ 20 images/)).toBeVisible({
    timeout: 15_000,
  });

  const startBatchBtn = page.getByRole("button", { name: /开始批量处理|Start Batch/ });
  await expect(startBatchBtn).toBeEnabled();
  await startBatchBtn.click();

  const exportZipBtn = page.getByRole("button", { name: /导出 ZIP|Download ZIP/ });
  await expect(exportZipBtn).toBeEnabled({ timeout: 60_000 });

  const downloadPromise = page.waitForEvent("download");
  await exportZipBtn.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.zip$/i);

  // 3. Navigate to Usage & Cost Dashboard (/usage) and switch lookback windows
  await page.getByRole("link", { name: /返回工作台|Workspace/ }).click();
  await expect(page).toHaveURL(/\/workspace/);
  await page.getByRole("link", { name: /用量与费用|Usage & Cost/ }).click();
  await expect(page).toHaveURL(/\/usage/);

  await expect(
    page.getByRole("heading", { name: /用量与费用统计看板|Usage & Cost/ }),
  ).toBeVisible();
  await expect(page.getByText(/估算总费用|Estimated Spend/)).toBeVisible();

  await page.getByRole("button", { name: /近 7 天|7 days/i }).click();
  await page.getByRole("button", { name: /近 90 天|90 days/i }).click();

  expect(pageErrors).toEqual([]);
  expect(consoleErrors.filter((msg) => !msg.includes("favicon.ico"))).toEqual([]);
});
