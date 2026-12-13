import { type Page, expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

// 64x64 solid PNG generated with pyvips; keeps the spec self-contained.
const ACCEPTANCE_IMAGE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAAtGVYSWZJSSoACAAAAAYAEgEDAAEAAAABAAAAGgEFAAEAAABWAAAAGwEFAAEAAABeAAAAKAEDAAEAAAACAAAAEwIDAAEAAAABAAAAaYcEAAEAAABmAAAAAAAAADhjAADoAwAAOGMAAOgDAAAGAACQBwAEAAAAMDIxMAGRBwAEAAAAAQIDAACgBwAEAAAAMDEwMAGgAwABAAAA//8AAAKgBAABAAAAQAAAAAOgBAABAAAAQAAAAAAAAACc6RMPAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAAT0lEQVRo3u3PQQkAAAgEsItjRCMaywi+hcEKLNXzWgQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQELgv/q4FL7OrIGgAAAABJRU5ErkJggg==",
  "base64",
);

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("\n"));
});

async function createSession(page: Page, layerCount: number): Promise<string> {
  const upload = await page.request.post("/api/assets/upload", {
    multipart: {
      file: {
        name: "acceptance.png",
        mimeType: "image/png",
        buffer: ACCEPTANCE_IMAGE,
      },
    },
  });
  expect(upload.ok()).toBeTruthy();
  const asset = (await upload.json()) as { id: string };

  const created = await page.request.post("/api/sessions", {
    data: {
      title: "Editor polish acceptance",
      source_asset_id: asset.id,
      canvas_width: 320,
      canvas_height: 240,
    },
  });
  expect(created.ok()).toBeTruthy();
  const session = (await created.json()) as {
    id: string;
    current_revision_id: string;
  };

  if (layerCount > 1) {
    const layers = Array.from({ length: layerCount }, (_, index) => ({
      id: `layer_${index}`,
      name: `Acceptance Layer ${index}`,
      kind: "raster",
      role: "object",
      asset_id: asset.id,
      z_index: index,
      visible: true,
      opacity: 1,
      transform: {
        x: 8 + index * 4,
        y: 8 + index * 4,
        scale_x: 0.4,
        scale_y: 0.4,
        rotation: 0,
        flip_x: false,
        flip_y: false,
      },
    }));
    const patched = await page.request.patch(`/api/sessions/${session.id}`, {
      data: {
        document: {
          schema_version: "1.0",
          canvas_width: 320,
          canvas_height: 240,
          active_layer_id: layers.at(-1)?.id ?? null,
          layers,
        },
        base_revision_id: session.current_revision_id,
        action_summary: "Seed acceptance layers",
      },
    });
    expect(patched.ok()).toBeTruthy();
  }

  return session.id;
}

test("save status transitions, failed retry, and leave protection", async ({ page }) => {
  await registerViaUi(page);
  const sessionId = await createSession(page, 1);

  await page.goto(`/editor/${sessionId}`);
  await expect(page.getByRole("status", { name: "Saved" })).toBeVisible();

  await page.route("**/api/sessions/**", async (route) => {
    if (route.request().method() !== "PATCH") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 900));
    await route.continue();
  });

  await page.getByRole("tab", { name: "Layers", exact: true }).click();
  await page.getByTitle("Hide layer").first().click();

  await expect(page.getByRole("status", { name: "Saving…" })).toBeVisible({
    timeout: 8000,
  });
  await expect(page.getByRole("status", { name: "Saved" })).toBeVisible({
    timeout: 15000,
  });
  await page.unroute("**/api/sessions/**");

  let failNextPatch = true;
  await page.route("**/api/sessions/**", async (route) => {
    if (route.request().method() === "PATCH" && failNextPatch) {
      failNextPatch = false;
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ error_code: "job.internal", detail: "forced save failure" }),
      });
      return;
    }
    await route.continue();
  });

  await page.getByTitle("Show layer").first().click();
  await expect(page.getByRole("status", { name: "Save failed" })).toBeVisible({
    timeout: 10000,
  });

  const dirtyUnload = await page.evaluate(() => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  });
  expect(dirtyUnload).toBe(true);

  await page.unroute("**/api/sessions/**");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByRole("status", { name: "Saved" })).toBeVisible({
    timeout: 15000,
  });
});

test("queued submission, composer draft, and 20-layer adjustment rendering", async ({ page }) => {
  await registerViaUi(page);
  const sessionId = await createSession(page, 20);
  const webglMessages: string[] = [];
  page.on("console", (message) => {
    const text = message.text();
    if (/too many active|context lost/i.test(text)) {
      webglMessages.push(text);
    }
  });

  // Block SSE before navigating so the initial EventSource connection is intercepted
  // and the queued 0% seed stays observable before any fast mock worker event arrives.
  await page.route("**/api/sessions/*/events", (route) => route.abort());
  await page.goto(`/editor/${sessionId}`);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30000 });

  await page.getByRole("tab", { name: "Layers", exact: true }).click();
  for (let index = 0; index < 20; index += 1) {
    await expect(page.getByText(`Acceptance Layer ${index}`, { exact: true })).toBeVisible();
  }

  await page.getByRole("tab", { name: "Adjust", exact: true }).click();
  const track = page.locator(".cursor-ew-resize").first();
  const box = await track.boundingBox();
  expect(box).not.toBeNull();
  if (box) {
    const adjustmentSaved = page.waitForResponse(
      (response) =>
        response.request().method() === "PATCH" &&
        new URL(response.url()).pathname === `/api/sessions/${sessionId}`,
    );
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    for (let step = 1; step <= 12; step += 1) {
      await page.mouse.move(box.x + box.width * (0.5 + step * 0.02), box.y + box.height / 2);
    }
    await page.mouse.up();
    expect((await adjustmentSaved).ok()).toBe(true);
  }
  await expect(page.getByRole("status", { name: "Saved" })).toBeVisible();
  await expect(page.locator("canvas").first()).toBeVisible();

  await page.getByRole("tab", { name: "AI", exact: true }).click();
  await page.getByRole("button", { name: "Run Remove background", exact: true }).click();
  await expect(page.getByText("0%", { exact: true })).toBeVisible({
    timeout: 8000,
  });

  const composer = page.getByPlaceholder(/Prompt AI/);
  await composer.fill("draft survives a running task");
  await expect(composer).toHaveValue("draft survives a running task");

  await page.getByTitle("Cancel task").click();
  await expect(page.getByText("0%", { exact: true })).toHaveCount(0);
  await expect(composer).toHaveValue("draft survives a running task");

  expect(webglMessages).toEqual([]);
});
