## 1. Ambiguity Guard

- [x] 1.1 Add `backend/app/agent/ambiguity.py` with Chinese/English aesthetic markers, measurable-target markers, out-of-domain exclusions, `detect_ambiguous_aesthetic(prompt)`, and a localized `clarification_reply(prompt)` with up to three options. Verify with `cd backend && uv run pytest tests/test_agent_ambiguity.py -q`.
- [x] 1.2 Integrate `ambiguity.py` into `mode_router.py` (under `auto` mode) and `backend/app/services/agent_svc.py::_run_clarify_turn` before `plan_graph`: persist the paired user/assistant messages atomically with `plan_id=None`, `meta` containing `"mode":"reply"`, `"clarification":true`, `"options":[...]`, `"suggestions":[...]`, `"resolved_mode":"clarify"`, and no plan/tool run/revision. Verify with a service test that counts messages, plans, tool runs, and revisions.
- [x] 1.3 Add negative tests proving “调亮一点”, “把标题字号改大一点”, “优化背景并换成海边”, and “make it brighter” do not hit the guard. Run `cd backend && uv run pytest tests/test_agent_ambiguity.py -q`.
- [x] 1.4 Add an English vague prompt test and a Chinese vague prompt test; assert the reply contains a question or concrete options in the matching language. Run the same test file.

## 2. Planner Prompt and Eval Coverage

- [x] 2.1 Update `backend/app/agent/planner.py` section 2 with a concrete rule and examples: no measurable target plus multiple plausible edits → one clarifying question, no tools. Verify with a prompt-content test or by checking the rendered system prompt text.
- [x] 2.2 Add a `cases.json` reply case for “帮我把它弄得好看一点” using `reply_fixture`; verify `cd backend && uv run pytest tests/eval -q`.
- [x] 2.3 Add or confirm eval cases for measurable targets (“调亮一点”, “把标题字号改大一点”) so the guard cannot silently block real edits; verify `just eval` from the repository root.

## 3. Upscale Geometry and Source Resolution

- [x] 3.1 Add a worker helper that resolves the target layer via the existing layer resolver and rewrites the document for upscale: target asset replaced in place; target `x`/`y`/crop scaled; other raster layers' `x`/`y`/`scale_x`/`scale_y` scaled; text `x`/`y`/`font_size` scaled; z-order/name/opacity/adjustments preserved. Verify with a focused unit test using a two-layer document.
- [x] 3.2 Rewrite `_run_upscale` to use the helper and the resolved layer's asset instead of `_get_base_image_bytes`; save the new asset and commit one revision with a clear action summary. Verify with `cd backend && uv run pytest tests/test_worker.py -q`.
- [x] 3.3 Reject a missing raster source with a stable error before provider invocation; assert no revision and no generated fallback image. Verify with a no-source worker test.
- [x] 3.4 Preserve provider provenance in `tool_run.result_data` (`source`, `fallback_reason`, `cost`, new asset/revision ids) after the rewrite. Verify with a Mock provider test asserting `source=mock`.

## 4. Upscale Regression Matrix

- [x] 4.1 Add a worker test for a single layer with non-zero exposure/temperature: canvas doubles, layer adjustments/opacity/position survive, no duplicate default layer. Verify `cd backend && uv run pytest tests/test_worker.py -k upscale -q`.
- [x] 4.2 Add a multi-layer test with a raster overlay and a text layer: overlay transforms and text font size scale with the canvas, z-order unchanged. Verify the same test command.
- [x] 4.3 Add a test for an explicit non-active `layer_id` and for a cropped target layer; assert only the target asset is replaced and the crop maps to the new asset. Verify the same test command.
- [x] 4.4 Add a failure test for a text-only or asset-less document; assert a failed run, no revision, and the stable error message. Verify the same test command.

## 5. Export Bit-Depth Coverage

- [x] 5.1 Keep the existing `_channel_max` normalization in `render_svc.py`; add a focused 16-bit PNG alpha test and confirm the 8-bit no-op fidelity test still passes. Verify `cd backend && uv run pytest tests/test_export_fidelity.py -q`.
- [x] 5.2 Add a 16-bit source with a non-zero adjustment test; assert the adjustment applies to normalized values and the output is not clipped. Verify the same test file.
- [x] 5.3 Confirm the 16-bit before/after artifacts in `docs/testing/artifacts/` still reproduce the fixed behavior; record the verification command in the change notes. (`cd backend && uv run pytest tests/test_export_fidelity.py -q` + `pyvips` check on `studio-sample.png` [ushort 2827..65535], `case1-export-before-fix.png` [uchar 255..255], `case1-export.png` [uchar 6..255], and `render_document` output [uchar 11..255]).

## 6. Browser Re-Test

- [x] 6.1 Re-run the ambiguous prompt “帮我把它弄得好看一点” in the studio; assert a clarification reply appears, the plan count is unchanged, and the revision count is unchanged. Capture a screenshot. (`docs/testing/screenshots/fix-trial-01-clarify.png`, `planCount=0`, `revisionCount=1`).
- [x] 6.2 Re-run “调亮一点” and “把当前图层做超分辨率放大，倍数设为 2 倍”; assert the explicit edit proceeds and the upscale preserves the prior brightness/geometry. Capture the before/after screenshot and plan trace. (`docs/testing/screenshots/fix-trial-02-before-upscale.png`, `docs/testing/screenshots/fix-trial-03-after-upscale.png`, `exposure=+0.18`, `2400x1600`, `plan_id=f5b4b250-5c81-4d3a-a93d-757323ba3021`, `source=mock`).
- [x] 6.3 Refresh after the upscale and export a PNG; assert the image opens, dimensions equal the canvas, and the previous appearance is preserved. Record the export path. (`docs/testing/screenshots/fix-trial-04-after-refresh.png`, `docs/testing/artifacts/fix-trial-upscale-export.png`, `2400x1600`, `uchar`, `91631` bytes).
- [x] 6.4 Inspect the Verify message; assert it no longer reports unintended brightness or composition loss. A remaining “模拟执行” reason is acceptable and must be reported as Mock provenance. (Verify message: `画布宽高已变为原来的 2 倍，但本次仅为模拟执行，无法确认真实超分辨率处理已完成。`).

## 7. Final Verification

- [x] 7.1 Run `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest`. All must pass.
- [x] 7.2 Run `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test` to confirm no frontend regression even though no UI code is expected to change.
- [x] 7.3 Run `just verify` from the repository root and confirm the new unit tests and eval cases are included.
- [x] 7.4 Update this change's checkboxes only after the corresponding commands pass; leave any failure with the command output and the shortest reproduction step.
