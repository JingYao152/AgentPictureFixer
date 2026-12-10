import path from "node:path";
import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";

const API_URL = process.env.E2E_API_URL ?? "http://127.0.0.1:8000/api/health";
const FRONTEND_URL = process.env.E2E_FRONTEND_URL ?? "http://127.0.0.1:5173";
const SCREENSHOTS_DIR =
  process.env.SHOWCASE_SCREENSHOTS_DIR ??
  path.resolve(process.cwd(), "../docs/testing/screenshots");
const CAPTURE = process.env.CAPTURE_SHOWCASE_SCREENSHOTS === "1";

async function reachable(url: string): Promise<boolean> {
  try {
    const response = await fetch(url);
    return response.ok;
  } catch {
    return false;
  }
}

test.beforeEach(async () => {
  const missing: string[] = [];
  if (!(await reachable(FRONTEND_URL))) missing.push(`frontend not running on ${FRONTEND_URL}`);
  if (!(await reachable(API_URL))) missing.push(`backend not running on ${API_URL}`);
  test.skip(missing.length > 0, missing.join("; "));
});

test("showcase sample launch, zero chrome overlap, custom glass selects, and layer thumbnails", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    localStorage.setItem(
      "studio.preferences",
      JSON.stringify({ state: { language: "zh-CN", theme: "dark" }, version: 0 }),
    );
  });

  // 0. Check opt-in demo login button if server enabled it, otherwise register normally
  const demoStatusResp = await page.request.get("/api/auth/demo/status");
  const demoEnabled =
    demoStatusResp.ok() &&
    ((await demoStatusResp.json()) as { enabled?: boolean }).enabled === true;
  if (demoEnabled) {
    await page.goto("/login");
    const demoButton = page.getByRole("button", { name: /一键体验演示账号|Try Demo Account/ });
    await expect(demoButton).toBeVisible();
    await demoButton.click();
    await expect(page).toHaveURL(/\/workspace/, { timeout: 20_000 });
  } else {
    await registerViaUi(page);
  }

  // 1. Capture Workspace showcase cards if requested, then launch sample
  const sampleButton = page.getByRole("button", { name: /落日拱门光影|Golden Hour Arch/ });
  await expect(sampleButton).toBeVisible();
  if (CAPTURE) {
    await page.waitForTimeout(300);
    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, "workspace-showcase.png"),
      fullPage: false,
    });
  }

  await sampleButton.click();
  await expect(page).toHaveURL(/\/editor\//, { timeout: 20_000 });
  await expect(page.getByRole("status", { name: /已保存|Saved/ })).toBeVisible({ timeout: 15_000 });
  // Wait for realtime SSE stream and preset catalog / raster texture to settle
  await expect(page.getByRole("status", { name: /未连接|Disconnected/ })).toHaveCount(0, {
    timeout: 15_000,
  });
  await page.waitForTimeout(600);

  // 1b. TopNav stays single-row compact (no vertical text wrapping)
  const topNavBox = await page.locator(".studio-top").boundingBox();
  expect(topNavBox).toBeTruthy();
  if (topNavBox) {
    expect(topNavBox.height).toBeLessThan(56);
  }

  // 2. BottomBar has zero native <select> and works via custom GlassSelect
  await expect(page.locator(".studio-bottom select")).toHaveCount(0);
  const zoomCombo = page.getByRole("combobox", { name: /缩放预设|Zoom preset/ });
  await expect(zoomCombo).toBeVisible();
  await zoomCombo.click();
  await page.getByRole("option", { name: "100%" }).click();
  await expect(zoomCombo).toContainText("100%");
  await zoomCombo.click();
  await page.getByRole("option", { name: /适应|Fit/ }).click();

  // 3. Provider capability trigger does not overlap AgentBar or Compare button, and uses static nouns
  const providerTrigger = page.getByRole("button", { name: /模型状态|Providers/ });
  if ((await providerTrigger.count()) > 0) {
    const providerBox = await providerTrigger.boundingBox();
    const promptBox = await page.locator(".studio-prompt").boundingBox();
    const compareBox = await page.locator(".studio-compare-btn").boundingBox();
    expect(providerBox).toBeTruthy();
    expect(promptBox).toBeTruthy();
    expect(compareBox).toBeTruthy();
    if (providerBox && promptBox) {
      const overlapsPrompt =
        providerBox.x < promptBox.x + promptBox.width &&
        providerBox.x + providerBox.width > promptBox.x &&
        providerBox.y < promptBox.y + promptBox.height &&
        providerBox.y + providerBox.height > promptBox.y;
      expect(overlapsPrompt).toBe(false);
    }

    await providerTrigger.click();
    const providerRegion = page.getByRole("region", { name: /模型状态|Providers/ });
    await expect(providerRegion).toBeVisible();
    const regionText = (await providerRegion.textContent()) ?? "";
    expect(regionText).not.toContain("抠图中");
    expect(regionText).not.toContain("放大中");
    expect(regionText).not.toContain("生成中");
    await page.keyboard.press("Escape");
  }

  // 4. Quick prompt chips are visible when conversation is empty
  await expect(page.getByTestId("agent-quick-prompts")).toBeVisible();

  // 5. Layer tab renders raster thumbnail and custom glass blend mode selector
  await page.getByRole("button", { name: /^(图层|Layers)$/ }).click();
  await expect(page.locator('[data-testid^="layer-thumb-raster-"]').first()).toBeVisible();
  await expect(page.locator(".studio-inspector select")).toHaveCount(0);

  // 6. Optional showcase screenshot refresh (dark & light polished captures)
  if (CAPTURE) {
    await page.getByRole("button", { name: /^(调整|Adjust)$/ }).click();
    await page.waitForTimeout(350);
    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, "01-editor-uploaded.png"),
      fullPage: false,
    });

    await page.getByRole("button", { name: /^(图层|Layers)$/ }).click();
    await page.waitForTimeout(250);
    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, "editor-layers-dark.png"),
      fullPage: false,
    });

    await page.getByRole("button", { name: /^(调整|Adjust)$/ }).click();
    await page.evaluate(() => {
      document.documentElement.dataset.theme = "light";
    });
    await page.waitForTimeout(350);
    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, "editor-light-polished.png"),
      fullPage: false,
    });

    // Switch back to dark mode, trigger a deterministic 2-step plan turn, verify non-obstructive left dock, and refresh agent-modes-plan.png
    await page.evaluate(() => {
      document.documentElement.dataset.theme = "dark";
    });
    await page.route("**/api/sessions/*/agent/turns", async (route) => {
      const plan = {
        id: "plan-showcase-1",
        session_id: "showcase",
        base_revision_id: null,
        user_prompt: "水平翻转并调暖一点",
        status: "pending_confirm",
        dag_steps: [
          {
            step_id: "step_0",
            tool_name: "flip_horizontal",
            status: "waiting",
            description: "Flip layer or canvas horizontally",
          },
          {
            step_id: "step_1",
            tool_name: "adjust_color",
            status: "waiting",
            description: "Adjust 11 color parameters",
            input_params: { exposure: 0.25, temperature: 0.3 },
          },
        ],
        created_at: new Date().toISOString(),
        error_message: null,
      };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          resolved_mode: "plan",
          iterations: 0,
          user_message: {
            id: "msg-u-showcase",
            session_id: "showcase",
            role: "user",
            content: "水平翻转并调暖一点",
            created_at: new Date().toISOString(),
          },
          assistant_message: {
            id: "msg-a-showcase",
            session_id: "showcase",
            role: "assistant",
            content: "Prepared edit plan.",
            plan_id: plan.id,
            plan,
            meta: { mode: "plan", resolved_mode: "plan" },
            created_at: new Date().toISOString(),
          },
          plan,
        }),
      });
    });

    const input = page.locator(".studio-prompt textarea");
    await input.fill("水平翻转并调暖一点");
    await input.press("Enter");
    await expect(page.getByText("水平翻转图层")).toBeVisible();
    await expect(page.getByText("曝光 +0.25 · 色温 +0.3")).toBeVisible();
    await page.waitForTimeout(550);

    const expandedBox = await page.locator(".studio-agent-drawer.is-expanded").boundingBox();
    expect(expandedBox).toBeTruthy();
    if (expandedBox) {
      // Docked to the left side (< 500px right edge) so the 1280px canvas center stays clear
      expect(expandedBox.x + expandedBox.width).toBeLessThan(500);
    }

    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, "agent-modes-plan.png"),
      fullPage: false,
    });
    await page.unroute("**/api/sessions/*/agent/turns");
  }
});
