import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("\n"));
});

test("generates, selects, exports, and survives refresh", async ({ page }, testInfo) => {
  const consoleErrors: string[] = [];
  const serverErrors: string[] = [];
  page.on("console", (message) => {
    const text = message.text();
    if (
      message.type() === "error" &&
      !text.includes("ResizeObserver") &&
      !text.includes("401 (Unauthorized)")
    ) {
      consoleErrors.push(text);
    }
  });
  page.on("response", (response) => {
    if (response.status() >= 500) {
      serverErrors.push(`${response.status()} ${response.url()}`);
    }
  });

  await registerViaUi(page);

  await page.getByRole("button", { name: "2", exact: true }).click();
  await page.getByRole("button", { name: "16:9", exact: true }).click();
  await page
    .getByPlaceholder(/A minimalist Nordic living room/)
    .fill("a red apple on a white table");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  await expect(page).toHaveURL(/\/editor\//, { timeout: 20_000 });
  await expect(page.locator("canvas").first()).toBeVisible({
    timeout: 20_000,
  });

  await expect(page.getByText("Generating").or(page.getByText("Candidates")).first()).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByText("Candidates").first()).toBeVisible({
    timeout: 300_000,
  });

  const candidate = page.getByAltText("Candidate 1").first();
  await expect(candidate).toBeVisible();
  await candidate.click();
  await expect(page.locator("canvas").first()).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL(/\/editor\//);
  await expect(page.locator("canvas").first()).toBeVisible({
    timeout: 30_000,
  });

  await page.getByRole("button", { name: "Layers", exact: true }).click();
  await expect(page.getByText("Opacity").first()).toBeVisible();
  await expect(page.getByTitle(/Undo/)).toBeVisible();
  await expect(page.getByTitle(/Redo/)).toBeVisible();

  await page.getByTitle("Crop Canvas").click();
  const stage = page.locator("canvas").first();
  const box = await stage.boundingBox();
  if (box) {
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.3);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.7, {
      steps: 5,
    });
    await page.mouse.up();
  }
  await expect(page.getByRole("button", { name: "Apply Crop" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();

  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect(page.getByText("File Format")).toBeVisible();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const download = await downloadPromise;
  const target = testInfo.outputPath("export.png");
  await download.saveAs(target);

  const { statSync } = await import("node:fs");
  expect(statSync(target).size).toBeGreaterThan(1000);

  expect(consoleErrors).toEqual([]);
  expect(serverErrors).toEqual([]);
});

test("applies the Japanese Fresh style preset through Inspector and Agent", async ({ page }) => {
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
    const context = canvas.getContext("2d");
    if (!context) return "";
    const gradient = context.createLinearGradient(0, 0, 64, 64);
    gradient.addColorStop(0, "#606060");
    gradient.addColorStop(1, "#a0a0a0");
    context.fillStyle = gradient;
    context.fillRect(0, 0, 64, 64);
    return canvas.toDataURL("image/png");
  });
  expect(dataUrl.startsWith("data:image/png;base64,")).toBe(true);

  const uploaded = await page.request.post("/api/assets/upload", {
    multipart: {
      file: {
        name: "preset-source.png",
        mimeType: "image/png",
        buffer: Buffer.from(dataUrl.split(",")[1] ?? "", "base64"),
      },
    },
  });
  expect(uploaded.ok()).toBe(true);
  const asset = (await uploaded.json()) as { id: string };

  const createSession = async (title: string): Promise<string> => {
    const response = await page.request.post("/api/sessions", {
      data: { title, source_asset_id: asset.id },
    });
    expect(response.ok()).toBe(true);
    return ((await response.json()) as { id: string }).id;
  };

  const readLayer = async (sessionId: string) => {
    const response = await page.request.get(`/api/sessions/${sessionId}`);
    if (!response.ok()) return null;
    const body = (await response.json()) as {
      document?: {
        layers?: Array<{
          asset_id?: string | null;
          adjustments?: Record<string, number>;
        }>;
      };
    };
    return body.document?.layers?.[0] ?? null;
  };

  const expectJapaneseFresh = async (sessionId: string) => {
    await expect
      .poll(
        async () => {
          const adjustments = (await readLayer(sessionId))?.adjustments;
          if (!adjustments) return "";
          return [
            adjustments.temperature,
            adjustments.saturation,
            adjustments.exposure,
            adjustments.highlights,
            adjustments.shadows,
          ].join(",");
        },
        { timeout: 30_000 },
      )
      .toBe("-0.15,-0.1,0.1,0.2,0.15");

    const layer = await readLayer(sessionId);
    expect(layer?.asset_id).toBe(asset.id);
    expect(layer?.adjustments?.temperature).toBeCloseTo(-0.15);
    expect(layer?.adjustments?.saturation).toBeCloseTo(-0.1);
    expect(layer?.adjustments?.exposure).toBeCloseTo(0.1);
    expect(layer?.adjustments?.highlights).toBeCloseTo(0.2);
    expect(layer?.adjustments?.shadows).toBeCloseTo(0.15);
    expect(layer?.adjustments?.contrast ?? 0).toBe(0);
    return layer;
  };

  const inspectorSession = await createSession("Style Preset Inspector");
  await page.goto(`/editor/${inspectorSession}`);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Japanese Fresh" }).click();
  const inspectorLayer = await expectJapaneseFresh(inspectorSession);

  const agentSession = await createSession("Style Preset Agent");
  await page.goto(`/editor/${agentSession}`);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  const promptInput = page.getByPlaceholder(/Prompt AI/);
  await promptInput.fill("调成日系清新");
  await promptInput.press("Enter");
  const agentLayer = await expectJapaneseFresh(agentSession);

  expect(agentLayer?.adjustments).toEqual(inspectorLayer?.adjustments);

  const rendered = await page.evaluate(
    async ({ assetId, sessionIds }) => {
      const decode = async (blob: Blob) => {
        const bitmap = await createImageBitmap(blob);
        const canvas = document.createElement("canvas");
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        const context = canvas.getContext("2d");
        if (!context) return null;
        context.drawImage(bitmap, 0, 0);
        const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
        let rgb = 0;
        for (let index = 0; index < data.length; index += 4) {
          rgb += (data[index] ?? 0) + (data[index + 1] ?? 0) + (data[index + 2] ?? 0);
        }
        return { width: bitmap.width, height: bitmap.height, rgb };
      };

      const original = await fetch(`/api/assets/${assetId}`)
        .then((response) => response.blob())
        .then(decode);
      const exported: Array<{ width: number; height: number; rgb: number } | null> = [];
      for (const sessionId of sessionIds) {
        const response = await fetch(`/api/sessions/${sessionId}/export`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ format: "png", scale: 1 }),
        });
        exported.push(await decode(await response.blob()));
      }
      return { original, exported };
    },
    { assetId: asset.id, sessionIds: [inspectorSession, agentSession] },
  );

  expect(rendered.original?.width).toBe(64);
  expect(rendered.exported[0]?.width).toBe(64);
  expect(rendered.exported[1]?.rgb).toBe(rendered.exported[0]?.rgb);
  expect(rendered.exported[0]?.rgb).not.toBe(rendered.original?.rgb);
});

test("composites masks and inserts candidates without flattening layers", async ({ page }) => {
  const makePng = (variant: "source" | "mask" | "imported") =>
    page.evaluate((kind) => {
      const canvas = document.createElement("canvas");
      canvas.width = 64;
      canvas.height = 64;
      const context = canvas.getContext("2d");
      if (!context) return "";
      if (kind === "source") {
        const gradient = context.createLinearGradient(0, 0, 64, 64);
        gradient.addColorStop(0, "#3366cc");
        gradient.addColorStop(1, "#99ccff");
        context.fillStyle = gradient;
        context.fillRect(0, 0, 64, 64);
      } else if (kind === "mask") {
        context.clearRect(0, 0, 64, 64);
        context.fillStyle = "#ffffff";
        context.fillRect(16, 16, 32, 32);
      } else {
        context.fillStyle = "#cc5533";
        context.fillRect(0, 0, 64, 64);
      }
      return canvas.toDataURL("image/png");
    }, variant);

  const upload = async (name: string, kind: "source" | "mask" | "imported") => {
    const dataUrl = await makePng(kind);
    const response = await page.request.post("/api/assets/upload", {
      multipart: {
        file: {
          name,
          mimeType: "image/png",
          buffer: Buffer.from(dataUrl.split(",")[1] ?? "", "base64"),
        },
      },
    });
    expect(response.ok()).toBe(true);
    return (await response.json()) as { id: string };
  };

  const readSession = async (sessionId: string) =>
    (await (await page.request.get(`/api/sessions/${sessionId}`)).json()) as {
      candidate_asset_ids?: string[];
      document?: {
        canvas_width?: number;
        layers?: Array<{
          name?: string;
          blend_mode?: string;
          mask_asset_id?: string | null;
          role?: string;
        }>;
      };
    };

  await registerViaUi(page);

  const source = await upload("source.png", "source");
  const created = await page.request.post("/api/sessions", {
    data: {
      title: "Compositing Session",
      source_asset_id: source.id,
      canvas_width: 64,
      canvas_height: 64,
    },
  });
  expect(created.ok()).toBe(true);
  const sessionId = ((await created.json()) as { id: string }).id;

  await page.goto(`/editor/${sessionId}`);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });

  // Every asynchronous AI tool has a direct entry.
  await page.getByRole("button", { name: "AI", exact: true }).click();
  for (const name of ["Generate image", "Select region", "Extract object", "Outpaint & upscale"]) {
    await expect(page.getByText(name)).toBeVisible();
  }

  // Blend mode change persists through the debounced document save.
  await page.getByRole("button", { name: "Layers", exact: true }).click();
  await page.getByRole("combobox", { name: "Blend Mode" }).click();
  await page.getByRole("option", { name: "Multiply" }).click();
  await expect
    .poll(async () => (await readSession(sessionId)).document?.layers?.[0]?.blend_mode, {
      timeout: 20_000,
    })
    .toBe("multiply");

  // Import a local image as a new raster layer.
  await page.getByLabel("Import Image Layer").setInputFiles({
    name: "imported.png",
    mimeType: "image/png",
    buffer: Buffer.from((await makePng("imported")).split(",")[1] ?? "", "base64"),
  });
  await expect
    .poll(async () => (await readSession(sessionId)).document?.layers?.length, {
      timeout: 20_000,
    })
    .toBe(2);

  // Persist a selection and bind it to the imported layer as a mask.
  const maskDataUrl = await makePng("mask");
  const selection = await page.request.post(`/api/sessions/${sessionId}/selection`, {
    multipart: {
      file: {
        name: "mask.png",
        mimeType: "image/png",
        buffer: Buffer.from(maskDataUrl.split(",")[1] ?? "", "base64"),
      },
    },
  });
  expect(selection.ok()).toBe(true);

  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Layers", exact: true }).click();
  await page
    .getByRole("button", { name: /imported\.png/ })
    .first()
    .click();
  const maskButton = page.getByRole("button", { name: "Use Selection as Mask" });
  await expect(maskButton).toBeEnabled({ timeout: 20_000 });
  await maskButton.click();
  await expect
    .poll(
      async () =>
        (await readSession(sessionId)).document?.layers?.find(
          (layer) => layer.name === "imported.png",
        )?.mask_asset_id ?? null,
      { timeout: 20_000 },
    )
    .not.toBeNull();

  // Generate a candidate, then insert it above the existing layers.
  const generated = await page.request.post(`/api/sessions/${sessionId}/generate`, {
    data: { prompt: "a blue square", count: 1, aspect_ratio: "1:1" },
  });
  expect(generated.ok()).toBe(true);
  await expect
    .poll(async () => (await readSession(sessionId)).candidate_asset_ids?.length ?? 0, {
      timeout: 300_000,
    })
    .toBeGreaterThan(0);

  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  const selectResponse = page.waitForResponse(
    (response) =>
      response.url().includes("/select-candidate") &&
      response.request().method() === "POST" &&
      response.ok(),
    { timeout: 20_000 },
  );
  await page.getByRole("button", { name: "Insert as Layer" }).first().click();
  const inserted = (await (await selectResponse).json()) as {
    document?: {
      canvas_width?: number;
      layers?: Array<{ role?: string }>;
    };
  };

  expect(inserted.document?.canvas_width).toBe(64);
  expect(inserted.document?.layers?.length).toBe(3);
  expect(inserted.document?.layers?.at(-1)?.role).toBe("object");
});

test("compares before and after across a saved crop", async ({ page }) => {
  const consoleErrors: string[] = [];
  const serverErrors: string[] = [];
  page.on("console", (message) => {
    const text = message.text();
    if (
      message.type() === "error" &&
      !text.includes("ResizeObserver") &&
      !text.includes("401 (Unauthorized)")
    ) {
      consoleErrors.push(text);
    }
  });
  page.on("response", (response) => {
    if (response.status() >= 500) {
      serverErrors.push(`${response.status()} ${response.url()}`);
    }
  });

  await registerViaUi(page);

  // A blank session starts at Revision 0; one crop commits Revision 1.
  await page.getByRole("button", { name: "Blank Canvas", exact: true }).first().click();
  await expect(page).toHaveURL(/\/editor\//, { timeout: 20_000 });
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20_000 });

  await page.getByTitle("Crop Canvas").click();
  const stage = page.locator("canvas").first();
  const box = await stage.boundingBox();
  if (box) {
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.3);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.7, {
      steps: 5,
    });
    await page.mouse.up();
  }
  await expect(page.getByRole("button", { name: "Apply Crop" })).toBeVisible();
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      response.url().includes("/api/sessions/") &&
      response.ok(),
    { timeout: 20_000 },
  );
  await page.getByRole("button", { name: "Apply Crop" }).click();
  await saved;

  // Reload so the split reads both versions from the server.
  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "History", exact: true }).click();
  await expect(page.getByText("#0", { exact: true })).toBeVisible();
  await expect(page.getByText("#1", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Split", exact: true }).click();
  await expect(page.getByText("Before · Rev #0")).toBeVisible();
  await expect(page.getByText("After · Rev #1")).toBeVisible();

  // Drag the divider, then zoom and pan the shared viewport.
  const divider = page.getByRole("separator", { name: "Comparison divider" });
  const dividerBox = await divider.boundingBox();
  if (dividerBox) {
    const midY = dividerBox.y + dividerBox.height / 2;
    await page.mouse.move(dividerBox.x + dividerBox.width / 2, midY);
    await page.mouse.down();
    await page.mouse.move(dividerBox.x + dividerBox.width / 2 + 120, midY, {
      steps: 5,
    });
    await page.mouse.up();
  }

  const canvasBox = await page.locator("canvas").first().boundingBox();
  if (canvasBox) {
    await page.mouse.move(
      canvasBox.x + canvasBox.width * 0.4,
      canvasBox.y + canvasBox.height * 0.4,
    );
    await page.mouse.wheel(0, -240);
    await page.mouse.down();
    await page.mouse.move(
      canvasBox.x + canvasBox.width * 0.45,
      canvasBox.y + canvasBox.height * 0.45,
      { steps: 5 },
    );
    await page.mouse.up();
  }
  await expect(page.getByText("Before · Rev #0")).toBeVisible();
  await expect(page.getByText("After · Rev #1")).toBeVisible();

  // Holding Compare still reveals Revision 0 and returns to the split.
  const compareButton = page.getByRole("button", { name: "Compare", exact: true });
  const compareBox = await compareButton.boundingBox();
  if (compareBox) {
    await page.mouse.move(
      compareBox.x + compareBox.width / 2,
      compareBox.y + compareBox.height / 2,
    );
    await page.mouse.down();
  }
  await expect(page.getByText("Before · Rev #0")).toBeHidden();
  await page.mouse.up();
  await expect(page.getByText("Before · Rev #0")).toBeVisible();

  // Split interactions never commit another revision.
  await page.getByRole("button", { name: "History", exact: true }).click();
  await expect(page.getByText("#1", { exact: true })).toBeVisible();
  await expect(page.getByText("#2", { exact: true })).toHaveCount(0);

  expect(consoleErrors).toEqual([]);
  expect(serverErrors).toEqual([]);
});
