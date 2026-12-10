import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("\n"));
});

test("creates, edits, persists, and exports a CJK text layer", async ({ page }) => {
  await registerViaUi(page);

  const created = await page.request.post("/api/sessions", {
    data: { title: "Text Layer E2E", canvas_width: 800, canvas_height: 600 },
  });
  expect(created.ok()).toBe(true);
  const session = (await created.json()) as { id: string };

  await page.goto(`/editor/${session.id}`);
  const stage = page.locator("canvas").first();
  await expect(stage).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "Text Layer (T)", exact: true }).click();
  const box = await stage.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.4);

  const overlay = page.getByTestId("text-edit-overlay");
  await expect(overlay).toBeVisible();
  await overlay.fill("夏日促销");
  await overlay.press("Enter");
  await expect(overlay).toHaveCount(0);

  // Double-click the committed text with the Select tool to reopen the editor.
  // The layer's top-left is the click point; the 32px text leaves only ~2px of
  // margin below +24 at the fitted zoom, so use a safely interior offset.
  await page.mouse.dblclick(box.x + box.width * 0.4 + 8, box.y + box.height * 0.4 + 8);
  await expect(overlay).toBeVisible();
  expect(await overlay.inputValue()).toBe("夏日促销");
  await overlay.press("Escape");
  await expect(overlay).toHaveCount(0);

  await expect
    .poll(
      async () => {
        const res = await page.request.get(`/api/sessions/${session.id}`);
        const body = (await res.json()) as {
          document?: { layers?: Array<{ kind?: string; text_content?: string | null }> };
        };
        return body.document?.layers?.some(
          (layer) => layer.kind === "text" && layer.text_content === "夏日促销",
        );
      },
      { timeout: 15_000 },
    )
    .toBe(true);

  const exported = await page.evaluate(async (sessionId: string) => {
    const response = await fetch(`/api/sessions/${sessionId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ format: "png", scale: 1 }),
    });
    const bitmap = await createImageBitmap(await response.blob());
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d");
    if (!context) return { width: 0, height: 0, lightPixels: 0 };
    context.drawImage(bitmap, 0, 0);
    const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
    let lightPixels = 0;
    for (let index = 0; index < data.length; index += 4) {
      if (data[index] > 200 && data[index + 1] > 200 && data[index + 2] > 200) {
        lightPixels += 1;
      }
    }
    return { width: bitmap.width, height: bitmap.height, lightPixels };
  }, session.id);

  expect(exported.width).toBe(800);
  expect(exported.height).toBe(600);
  expect(exported.lightPixels).toBeGreaterThan(50);
});
