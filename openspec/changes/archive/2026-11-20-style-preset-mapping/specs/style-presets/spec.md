# style-presets Specification

## Purpose

Give users named, adjustable color recipes that produce consistent document edits from the conversation and the Inspector.

## ADDED Requirements

### Requirement: Shared Built-in Preset Catalog

The system SHALL provide Japanese Fresh, Cinematic, and Retro Film as built-in presets, each with a stable ID, English and Simplified Chinese labels, and a patch containing valid color adjustment values. Both entry points SHALL use the same definitions.

#### Scenario: Same recipe in the Agent and Inspector
- **WHEN** a user applies Japanese Fresh through each entry point to a raster layer with the same initial adjustments
- **THEN** both resulting layer adjustment objects MUST contain the same values

### Requirement: Apply a Preset as an Editable Color Patch

Applying a preset SHALL set only the listed parameter values on one editable raster layer, using absolute values. Unlisted adjustments and the original asset reference MUST be preserved. The application SHALL commit as one color edit and support subsequent slider edits and undo.

#### Scenario: Preset preserves unspecified adjustments
- **WHEN** Japanese Fresh is applied to a layer with an existing contrast adjustment
- **THEN** the named fields MUST be set to the recipe and the contrast value MUST be preserved

#### Scenario: Missing or ineligible target
- **WHEN** the entry point's target is absent, locked, or a text layer
- **THEN** the interface MUST disable application or report the reason, and the preset MUST NOT alter any layer or create a revision

### Requirement: Inspector Preset Selection

The Inspector SHALL present the localized preset names in the raster color controls and apply the selected recipe to the currently selected raster layer.

#### Scenario: Apply and refine a preset
- **WHEN** the user selects a preset in the Inspector and then adjusts an individual color slider
- **THEN** the preset values MUST be visible in the controls after the first commit, and the subsequent slider edit MUST retain the other values
