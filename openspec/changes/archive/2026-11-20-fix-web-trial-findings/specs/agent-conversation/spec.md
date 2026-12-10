## ADDED Requirements

### Requirement: Ambiguous Aesthetic Instruction Clarification

When a user instruction contains an aesthetic goal but no measurable editing target, and more than one editing interpretation is plausible, the agent SHALL return a clarification reply instead of a plan. The reply MUST ask a question or present concrete options in the user's language. The turn MUST persist a paired user message and assistant message, MUST set `plan_id` to null, and MUST NOT create an `ExecutionPlan`, `ToolRun`, or revision.

Instructions that name at least one measurable target—exposure or brightness, contrast, color or temperature, crop or composition, size or resolution, a specific layer or background, text content or font, rotation or flip, or an active selection—MUST NOT be blocked by this clarification guard; they continue through the normal planner path.

#### Scenario: Vague aesthetic request asks for clarification
- **WHEN** the user sends "帮我把它弄得好看一点" with no target or amount
- **THEN** the assistant MUST reply with a clarification question or options, `plan` MUST be null, and the current revision MUST be unchanged.

#### Scenario: Measurable brightness request proceeds
- **WHEN** the user sends "调亮一点"
- **THEN** the agent MUST treat brightness as a measurable target and MUST NOT be blocked by the aesthetic clarification guard.

#### Scenario: Explicit target with vague wording proceeds
- **WHEN** the user sends "帮我优化一下背景，换成海边"
- **THEN** the background target MUST take precedence over the vague word and the normal planning path MUST run.

#### Scenario: English vague request asks in English
- **WHEN** the user sends "make it look better" without a target
- **THEN** the clarification reply MUST be in English and MUST contain a question or concrete options.

#### Scenario: Clarification creates no work
- **WHEN** a clarification reply is persisted
- **THEN** the database MUST contain one user message and one assistant message for the turn and MUST contain no new plan, tool run, or revision.
