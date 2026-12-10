import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";

const SESSION_PATCH_DELAY_MS = 1_200;

test("serializes saves and adopts revisions across tabs", async ({ page, context }) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "studio.preferences",
      JSON.stringify({ state: { language: "en" }, version: 0 }),
    );
  });
  await registerViaUi(page);

  const dataUrl = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 64;
    canvas.height = 64;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "";
    ctx.fillStyle = "#808080";
    ctx.fillRect(0, 0, 64, 64);
    return canvas.toDataURL("image/png");
  });
  const uploaded = await page.request.post("/api/assets/upload", {
    multipart: {
      file: {
        name: "concurrency.png",
        mimeType: "image/png",
        buffer: Buffer.from(dataUrl.split(",")[1] ?? "", "base64"),
      },
    },
  });
  expect(uploaded.ok()).toBe(true);
  const asset = (await uploaded.json()) as { id: string };
  const created = await page.request.post("/api/sessions", {
    data: { title: "Concurrency acceptance", source_asset_id: asset.id },
  });
  expect(created.ok()).toBe(true);
  const session = (await created.json()) as { id: string };
  const editorUrl = `/editor/${session.id}`;

  await page.goto(editorUrl);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: "Layers", exact: true }).click();
  await expect(page.getByText("Opacity").first()).toBeVisible();

  const saveResponse = (target: typeof page) =>
    target.waitForResponse(
      (response) =>
        response.request().method() === "PATCH" &&
        response.url().includes(`/api/sessions/${session.id}`),
    );

  // Establish a saved baseline in both directions.
  let saved = saveResponse(page);
  await page.getByTitle("Hide layer").first().click();
  expect((await saved).status()).toBe(200);
  saved = saveResponse(page);
  await page.getByTitle("Show layer").first().click();
  expect((await saved).status()).toBe(200);

  let inFlight = 0;
  let maxInFlight = 0;
  const bases: Array<string | undefined> = [];
  const revisions: string[] = [];
  await page.route(`**/api/sessions/${session.id}`, async (route) => {
    const request = route.request();
    if (request.method() !== "PATCH") {
      await route.continue();
      return;
    }
    inFlight += 1;
    maxInFlight = Math.max(maxInFlight, inFlight);
    const payload = request.postDataJSON() as { base_revision_id?: string };
    bases.push(payload.base_revision_id);
    const response = await route.fetch();
    const body = (await response.json()) as { current_revision_id?: string };
    if (body.current_revision_id) revisions.push(body.current_revision_id);
    await new Promise((resolve) => setTimeout(resolve, SESSION_PATCH_DELAY_MS));
    await route.fulfill({ response });
    inFlight -= 1;
  });

  const firstSaveStarted = saveResponse(page);
  await page.getByTitle("Hide layer").first().click();
  await firstSaveStarted;
  await page.getByTitle("Show layer").first().click();

  await expect.poll(() => bases.length, { timeout: 15_000 }).toBe(2);
  await expect.poll(() => inFlight, { timeout: 15_000 }).toBe(0);

  expect(maxInFlight).toBe(1);
  expect(bases[1]).toBe(revisions[0]);
  await expect(page.getByText("Canvas updated elsewhere")).toHaveCount(0);

  // A clean second tab adopts the revision produced by the first tab.
  const secondTab = await context.newPage();
  await secondTab.goto(editorUrl);
  await expect(secondTab.locator("canvas").first()).toBeVisible({
    timeout: 20_000,
  });
  await secondTab.getByRole("button", { name: "Layers", exact: true }).click();
  await expect(secondTab.getByText("Opacity").first()).toBeVisible();
  await expect(secondTab.getByTitle("Hide layer").first()).toBeVisible();

  saved = saveResponse(page);
  await page.getByTitle("Hide layer").first().click();
  expect((await saved).status()).toBe(200);
  await expect(secondTab.getByTitle("Show layer").first()).toBeVisible({
    timeout: 15_000,
  });
  await expect(secondTab.getByText("Canvas updated elsewhere")).toHaveCount(0);
});
