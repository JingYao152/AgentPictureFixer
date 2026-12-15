# tool-registry-and-dag-planner Specification (Delta)

## MODIFIED Requirements

### Requirement: LangGraph Planning and DAG Generation
The system SHALL provide a LangGraph state machine (`Plan -> Validate -> End`) that converts natural language user prompts into a structured `ExecutionPlan` containing `DAGStep` nodes or a conversational outcome. The planning node MUST use a configured planning model bound to all registered `ToolSpec` signatures (OpenAI function calling shape), passing a rich canvas summary (canvas size, ordered layer ids/names/roles, layer transforms, non-zero color adjustment values, text layer attributes up to 120 characters, active selection status, active layer, and recent revision summaries) alongside recent conversation history and the user goal. The planner system prompt MUST define general contracts for:
- Symbolic derived-layer referencing (`"active_layer"`) when a multi-step plan chains follow-up edits onto a layer created or separated by an upstream step (such as `decompose_layers`, `remove_background`, `extract_object_to_layer`, or `generate_image`), emitting all requested steps in order in the same plan.
- Optional asset UUID parameter hygiene: layer identifiers MUST NOT be passed into `*_asset_id` UUID fields, and optional `*_asset_id` fields MUST be omitted unless an explicit UUID is present in `Current canvas`.
- Revision rollback routing: undo, rollback, and revision-revert intents MUST call `revert_revision` (omitting `target_revision_number` to undo the last edit, or passing an explicit revision number when specified) rather than manually reversing prior edits with another tool.

During multi-turn planning follow-up loops, when an assistant message includes tool calls with non-empty string call identifiers, the planner MUST append matching `ToolMessage` acknowledgements before sending the continuation prompt, and MUST normalize `None`-valued optional parameters when deduplicating repeated tool calls.

#### Scenario: Multi-step layer decomposition followed by subject transform
- **WHEN** a user submits a composite instruction that splits or extracts a subject layer and then transforms or edits that derived subject layer (such as decomposing into subject and background and scaling the subject)
- **THEN** the planner MUST emit both steps in order in the same plan, omit optional `source_asset_id` unless an explicit asset UUID is present, and target the derived subject layer via `"active_layer"`.

#### Scenario: Undo last edit routes to revert_revision
- **WHEN** a user asks to undo the previous edit or revert to an earlier revision on a canvas with recorded revision history and non-zero layer adjustments
- **THEN** the planner MUST emit `revert_revision` rather than counter-adjusting parameters via another editing tool.

#### Scenario: Multi-turn follow-up acknowledges prior tool calls and deduplicates null-equivalent repeats
- **WHEN** a planning model emits tool calls with call IDs on turn 0 and the planner sends a continuation turn
- **THEN** the planner MUST include matching `ToolMessage` acknowledgements for those call IDs and MUST deduplicate repeated calls whose only difference is explicit `None` optional parameters.
