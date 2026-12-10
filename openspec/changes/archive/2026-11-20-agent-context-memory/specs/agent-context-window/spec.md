# agent-context-window Specification

## Purpose

Ground follow-up editing requests in the layers and selections of the current session so users can continue an edit after switching tools or reloading the editor.

## ADDED Requirements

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
