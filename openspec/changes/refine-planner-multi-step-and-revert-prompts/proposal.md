# Refine Planner Multi-Step Derived Layer References and Revert Tool Selection

## Why

During live agent evaluation on `qwen-token-plan/qwen3.8-flash` (20/22 passing), two general planning contract gaps caused the only remaining failures:

1. **Multi-step derived-layer planning & asset UUID hygiene (`multi-decompose-and-scale`)**:
   - The planner system prompt instructed models to reference layer IDs from `Current canvas`, without specifying how downstream steps should reference layers created or separated by an upstream step (such as `decompose_layers`, `remove_background`, `extract_object_to_layer`, or `generate_image`), or forbidding layer IDs (`layer_1`) from being passed into optional UUID fields (`source_asset_id`, `mask_asset_id`).
   - Additionally, `plan_with_llm` appended `_FOLLOW_UP` after an `AIMessage` containing `tool_calls` without matching `ToolMessage` acknowledgements, and computed deduplication signatures without normalizing `None`-valued optional parameters. On OpenAI-compatible gateways like Qwen, unanswered `tool_calls` caused the planner to re-emit the first step instead of either emitting the remaining step(s) or terminating cleanly.
2. **Undo / revision-revert routing clarity (`single-revert-revision`)**:
   - When `Current canvas` exposes prior non-zero adjustments alongside revision history, the planner prompt did not explicitly state that undo/rollback requests must call `revert_revision` rather than manually reversing prior edits with another tool.

## What Changes

- Clarify `PLANNER_SYSTEM_PROMPT` in `backend/app/agent/planner.py` with three general, non-case-specific planning rules:
  1. Derived-layer symbolic reference (`"active_layer"`) for follow-up steps chained after layer-creating/splitting tools, emitting all requested steps in order in the same plan.
  2. Strict UUID hygiene: never pass a layer ID into `*_asset_id` UUID fields; omit optional `*_asset_id` fields unless an explicit UUID appears in `Current canvas`.
  3. Revision rollback boundary: always route undo/rollback/revert intents to `revert_revision` rather than manually counter-editing prior adjustments.
- Update `plan_with_llm` in `backend/app/agent/planner.py` to:
  1. Emit `ToolMessage(content="Planned.", tool_call_id=...)` acknowledgements for tool calls that carry a `call_id` before appending `_FOLLOW_UP`, preserving backward compatibility with fake test messages lacking `id`.
  2. Normalize `None`-valued optional parameters when computing the step deduplication signature.
- Add unit tests in `backend/tests/test_planner.py` covering the new prompt rules, `ToolMessage` follow-up acknowledgements, and `None`-parameter deduplication.
- Re-record verified live evaluation fixtures and update `backend/tests/eval/baseline.json` for `qwen-token-plan/qwen3.8-flash`.

## Non-Goals

- No hardcoding or special-casing for evaluation instructions.
- No changes to public REST OpenAPI schemas (`backend/app/tools/defs.py` and `backend/openapi.json` remain unchanged).
- No changes to `app/core/config.py`, `app/providers/**`, `scripts/remote_sam_service.py`, or `app/mcp/**`.
