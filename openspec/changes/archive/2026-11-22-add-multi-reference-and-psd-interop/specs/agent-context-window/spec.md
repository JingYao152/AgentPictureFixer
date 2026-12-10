# agent-context-window Specification — Delta

## ADDED Requirements

### Requirement: Explicit Layer Mention and Cross-Layer Reference Binding
When a user prompt contains `@<layer_name>` mentions or cross-layer reference phrases naming a `reference` or `object` layer alongside a target layer, the context resolver SHALL resolve the mentioned layer IDs from the current `LayerDocument` and bind them to `reference_layer_ids` on the planned generative or inpainting step.

#### Scenario: Resolve @layer mention into reference_layer_ids
- **WHEN** the canvas has a layer named `ProductBag` and the user asks "把 @ProductBag 放到模特手里"
- **THEN** the planned `replace_selection` or `generate_image` step MUST include `ProductBag`'s layer ID in `reference_layer_ids`.
