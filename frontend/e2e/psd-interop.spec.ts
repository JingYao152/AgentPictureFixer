import { expect, test } from "playwright/test";
import { registerViaUi } from "./auth";
import { stackProblems } from "./stack";

test.beforeEach(async () => {
  const problems = await stackProblems();
  test.skip(problems.length > 0, problems.join("\n"));
});

test("exports a layered PSD and imports it as a new session", async ({ page }, testInfo) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "studio.preferences",
      JSON.stringify({ state: { language: "en" }, version: 0 }),
    );
  });
  await registerViaUi(page);

  const dataUrl = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 96;
    canvas.height = 96;
    const context = canvas.getContext("2d");
    if (!context) return "";
    context.fillStyle = "#2f6f45";
    context.fillRect(0, 0, 96, 96);
    return canvas.toDataURL("image/png");
  });
  expect(dataUrl.startsWith("data:image/png;base64,")).toBe(true);

  const uploaded = await page.request.post("/api/assets/upload", {
    multipart: {
      file: {
        name: "psd-source.png",
        mimeType: "image/png",
        buffer: Buffer.from(dataUrl.split(",")[1] ?? "", "base64"),
      },
    },
  });
  expect(uploaded.ok()).toBe(true);
  const asset = (await uploaded.json()) as { id: string };

  const created = await page.request.post("/api/sessions", {
    data: { title: "PSD round trip", source_asset_id: asset.id },
  });
  expect(created.ok()).toBe(true);
  const session = (await created.json()) as {
    id: string;
    current_revision: { id: string };
    document: {
      canvas_width: number;
      canvas_height: number;
      layers: Array<Record<string, unknown>>;
    };
  };

  const updated = await page.request.patch(`/api/sessions/${session.id}`, {
    data: {
      document: {
        canvas_width: session.document.canvas_width,
        canvas_height: session.document.canvas_height,
        layers: [
          ...session.document.layers,
          {
            id: "layer_headline",
            name: "Headline",
            kind: "text",
            role: "text",
            text_content: "Sale",
            font_size: 20,
            font_color: "#FFCC00",
            transform: { x: 8, y: 10 },
            z_index: 1,
          },
        ],
      },
      base_revision_id: session.current_revision.id,
      action_summary: "Add headline",
    },
  });
  expect(updated.ok()).toBe(true);

  await page.goto(`/editor/${session.id}`);
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "Export", exact: true }).click();
  await page.getByRole("button", { name: "psd", exact: true }).click();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const download = await downloadPromise;
  const target = testInfo.outputPath("export.psd");
  await download.saveAs(target);

  const { readFileSync } = await import("node:fs");
  const exported = readFileSync(target);
  expect(exported.subarray(0, 4).toString()).toBe("8BPS");

  await page.goto("/workspace");
  await page.locator('input[type="file"]').first().setInputFiles(target);
  await expect(page).toHaveURL(/\/editor\//, { timeout: 60_000 });
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Layers", exact: true }).click();
  await expect(page.getByText("Headline").first()).toBeVisible();
});

test("multi-reference requests are explicitly accepted or rejected", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "studio.preferences",
      JSON.stringify({ state: { language: "en" }, version: 0 }),
    );
  });
  await registerViaUi(page);

  const makePng = async (name: string) => {
    const dataUrl = await page.evaluate(
      (color) => {
        const canvas = document.createElement("canvas");
        canvas.width = 64;
        canvas.height = 64;
        const context = canvas.getContext("2d");
        if (!context) return "";
        context.fillStyle = color;
        context.fillRect(0, 0, 64, 64);
        return canvas.toDataURL("image/png");
      },
      name === "base" ? "#4060a0" : "#c87820",
    );
    const response = await page.request.post("/api/assets/upload", {
      multipart: {
        file: {
          name: `${name}.png`,
          mimeType: "image/png",
          buffer: Buffer.from(dataUrl.split(",")[1] ?? "", "base64"),
        },
      },
    });
    expect(response.ok()).toBe(true);
    return ((await response.json()) as { id: string }).id;
  };

  const baseAsset = await makePng("base");
  const refAsset = await makePng("ref");
  const created = await page.request.post("/api/sessions", {
    data: { title: "Reference contract", source_asset_id: baseAsset },
  });
  expect(created.ok()).toBe(true);
  const session = (await created.json()) as {
    id: string;
    current_revision: { id: string };
    document: {
      canvas_width: number;
      canvas_height: number;
      layers: Array<Record<string, unknown>>;
    };
  };

  const patched = await page.request.patch(`/api/sessions/${session.id}`, {
    data: {
      document: {
        canvas_width: session.document.canvas_width,
        canvas_height: session.document.canvas_height,
        layers: [
          ...session.document.layers,
          {
            id: "layer_reference",
            name: "StyleRef",
            kind: "raster",
            role: "reference",
            asset_id: refAsset,
            visible: false,
            z_index: 1,
          },
        ],
      },
      base_revision_id: session.current_revision.id,
      action_summary: "Add reference layer",
    },
  });
  expect(patched.ok()).toBe(true);

  const capabilities = await page.request.get("/api/providers/capabilities");
  const rows = (await capabilities.json()) as {
    tasks: Array<{ task: string; supports_multi_reference: boolean }>;
  };
  const supportsReference = rows.tasks.find(
    (row) => row.task === "generate",
  )?.supports_multi_reference;

  const queued = await page.request.post(`/api/sessions/${session.id}/execute-tool`, {
    data: {
      tool_name: "generate_image",
      input_params: {
        prompt: "catalog scene",
        count: 1,
        width: 256,
        height: 256,
        reference_layer_ids: ["layer_reference"],
      },
    },
  });
  expect(queued.status()).toBe(202);
  const runId = ((await queued.json()) as { tool_run_id: string }).tool_run_id;

  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/api/tool-runs/${runId}`);
        if (!response.ok()) return "pending";
        return ((await response.json()) as { status: string }).status;
      },
      { timeout: 300_000 },
    )
    .toMatch(/succeeded|failed/);

  const finalRun = (await (await page.request.get(`/api/tool-runs/${runId}`)).json()) as {
    status: string;
    error_code?: string;
  };

  if (supportsReference) {
    expect(finalRun.status).toBe("succeeded");
  } else {
    expect(finalRun.status).toBe("failed");
    expect(finalRun.error_code).toBe("provider.multi_reference_unsupported");
  }
});
