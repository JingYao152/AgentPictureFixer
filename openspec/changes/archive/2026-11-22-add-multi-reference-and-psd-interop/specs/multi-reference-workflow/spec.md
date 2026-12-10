## Purpose

Defines multi-image reference conditioning across canvas layers, `@layer` mention resolution in the editing agent, and explicit provider capability enforcement for reference-guided generation and editing.

## ADDED Requirements

### Requirement: Reference Layer Role and Multi-Image Conditioning
`LayerNode.role` SHALL accept `"reference"` in addition to `base`, `subject`, `background`, `object`, and `text`. Generative and inpainting tools (`generate_image`, `replace_selection`, `replace_background`) SHALL accept an optional `reference_layer_ids` list (up to 4 layer IDs), resolving each referenced raster layer's image bytes (including hidden reference layers) and passing them to the selected vision provider alongside the prompt.

#### Scenario: Generate scene conditioned on two reference layers
- **WHEN** a user runs `replace_background` or `generate_image` with two `reference_layer_ids` (one product layer and one style reference layer)
- **THEN** the worker MUST load both layers' image bytes, pass them as `reference_images` to the provider, and persist the generated result as a new revision or candidate.

#### Scenario: Hidden reference layer remains usable
- **WHEN** a layer with `role="reference"` has `visible=false` so it does not clutter the final composite
- **THEN** referencing its ID in `reference_layer_ids` MUST still supply its image bytes to the provider while keeping it excluded from flattened export.

### Requirement: Explicit Rejection When Provider Lacks Multi-Reference Support
When a tool invocation supplies non-empty `reference_layer_ids` and no configured provider for that task supports multi-image reference conditioning, the system SHALL fail with a stable error (`provider.multi_reference_unsupported`) rather than silently dropping the reference images.

#### Scenario: Single-image provider rejects multi-reference request
- **WHEN** `generate_image` is invoked with `reference_layer_ids` while only a text-only generation provider is configured
- **THEN** the run MUST fail with `provider.multi_reference_unsupported` and MUST NOT silently generate an unconditioned image.

### Requirement: Canvas Reference Picker and Mention Autocomplete
The editor's `AiToolsPanel` and `AgentBar` SHALL allow users to attach up to 4 canvas layers as reference inputs via a layer picker or `@layer` mention autocomplete in the prompt input.

#### Scenario: Select reference layers via @ mention in AgentBar
- **WHEN** the user types `@` in the `AgentBar` prompt input
- **THEN** an autocomplete popover MUST list current canvas layers and insert the selected layer reference into the turn payload.
