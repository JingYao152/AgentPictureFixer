# agent-context-window Specification

## Purpose

Ground follow-up editing requests in the layers and selections of the current session so users can continue an edit after switching tools or reloading the editor.

## Requirements

### Requirement: References Use Committed Editing Evidence

For a follow-up that refers to a prior edit, the agent SHALL consider at most eight recent, committed layer edits from the session's conversation window. Each candidate MUST identify the actual layer and committed revision. The target MUST still exist in the current document. A relative edit MUST use the current layer values rather than replaying historical parameters.

#### Scenario: Follow-up targets the previous layer after refresh
- **WHEN** the agent successfully adjusts a portrait layer, the user selects the background, reloads, and asks to brighten the portrait again by referring to it as "它"
- **THEN** the next edit MUST target the portrait layer and calculate exposure from its current value

#### Scenario: Pending work is not a completed edit
- **WHEN** the requested referent is the output of a plan awaiting confirmation or an unfinished worker step
- **THEN** the agent MUST ask for a target or report that the relevant edit is pending, with no new plan, tool run, or revision

#### Scenario: Missing or ambiguous reference
- **WHEN** the referenced layer is absent, locked for the requested edit, or cannot be uniquely identified from the eligible candidates
- **THEN** the agent MUST ask a targeted question or report the lock, with no new plan, tool run, or revision

### Requirement: Selection Reference Follows Turn Scope

A follow-up explicitly referring to the selection SHALL bind only to the active selection for the current session revision and only if the turn allows selection context.

#### Scenario: Current selection is available
- **WHEN** the user refers to "刚才那个选区" with a valid active selection and selection context enabled
- **THEN** the referenced region MUST be that selection

#### Scenario: Prior selection is unavailable
- **WHEN** the prior selection has been cleared, belongs to a different revision, or is excluded from the turn
- **THEN** the agent MUST request a target and leave the document unchanged

### Requirement: Explicit Layer Mention and Cross-Layer Reference Binding
When a user prompt contains `@<layer_name>` mentions or cross-layer reference phrases naming a `reference` or `object` layer alongside a target layer, the context resolver SHALL resolve the mentioned layer IDs from the current `LayerDocument` and bind them to `reference_layer_ids` on the planned generative or inpainting step.

#### Scenario: Resolve @layer mention into reference_layer_ids
- **WHEN** the canvas has a layer named `ProductBag` and the user asks "把 @ProductBag 放到模特手里"
- **THEN** the planned `replace_selection` or `generate_image` step MUST include `ProductBag`'s layer ID in `reference_layer_ids`.
