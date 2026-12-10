# agent-execution-modes Specification — Delta

## MODIFIED Requirements

### Requirement: Automatic Mode Routing

In `auto` mode, the system SHALL route to ReAct when the instruction explicitly asks for iterative or observational editing, such as trying one adjustment and then deciding the next step from the result. It SHALL route to Plan-And-Execute when the instruction contains multiple explicit edits, destructive operations, asynchronous tools, or work that requires human confirmation. It SHALL return a conversational reply without a plan or revision when the instruction is advisory or lacks a measurable target and has multiple plausible interpretations. Explicit `react` and `plan` selections MUST bypass automatic routing.

A standalone `auto` instruction that exactly matches one supported preset name or application phrase SHALL resolve to a single-step Plan-And-Execute edit with the preset's color patch and the document's active layer as its target. The planner MUST produce this step deterministically. Questions, negations, and compound requests SHALL retain their full input for normal routing.

#### Scenario: Iterative instruction routes to ReAct
- **WHEN** the user sends an instruction such as "先提亮一点看看效果，再决定下一步"
- **THEN** `auto` MUST resolve to ReAct and the turn MUST execute one tool at a time with observations between steps.

#### Scenario: Multi-action instruction routes to plan
- **WHEN** the user sends an instruction containing multiple explicit edits, such as removing the background, flipping horizontally, and warming the image
- **THEN** `auto` MUST resolve to Plan-And-Execute and produce a validated DAG plan.

#### Scenario: Advisory or ambiguous instruction returns a reply
- **WHEN** the user asks for advice or gives an instruction with no measurable target and multiple plausible interpretations
- **THEN** `auto` MUST persist an assistant reply that asks one clarifying question or offers concrete options, MUST set `plan` to null, and MUST NOT create a tool run or revision.

#### Scenario: Explicit mode overrides routing
- **WHEN** the user explicitly selects `react` or `plan` for a turn
- **THEN** the system MUST use that mode even when automatic routing would have chosen the other mode.

#### Scenario: Standalone preset creates a deterministic plan
- **WHEN** `auto` receives "调成日系清新" with an editable raster layer active
- **THEN** the turn MUST create a plan with one `adjust_color` step containing the catalog values and MUST skip the LLM planner

#### Scenario: Preset name in a question or compound request
- **WHEN** `auto` receives "这张图适合日系清新吗？" or "调成日系清新，然后去背景"
- **THEN** the full instruction MUST reach normal routing and MUST NOT be reduced to the standalone preset step
