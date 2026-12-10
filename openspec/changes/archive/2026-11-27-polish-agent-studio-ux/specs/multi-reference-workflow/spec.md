## MODIFIED Requirements

### Requirement: Canvas Reference Picker and Mention Autocomplete
The editor's `AiToolsPanel` and `AgentBar` SHALL allow users to attach up to 4 canvas layers as reference inputs via a layer picker or `@layer` mention autocomplete in the prompt input. In `AgentBar`, `@layer` mention autocomplete SHALL continue matching layer names that contain whitespace (such as `"Base Image"`), SHALL provide an explicit `@` trigger control beside the input for discoverability, and SHALL display removable visual chips for attached reference layers alongside the prompt.

#### Scenario: Select reference layers via @ mention in AgentBar
- **WHEN** the user types `@` in the `AgentBar` prompt input
- **THEN** an autocomplete popover MUST list current canvas layers and insert the selected layer reference into the turn payload.

#### Scenario: Select reference layer containing spaces via @ mention in AgentBar
- **WHEN** the canvas contains a layer named `"Base Image"` and the user types `@Base ` in the `AgentBar` prompt input
- **THEN** the autocomplete popover MUST keep matching `"Base Image"` across the space and allow inserting `@Base Image` into the prompt.

#### Scenario: Discoverable layer reference picker button and chips
- **WHEN** the user activates the `@` layer-reference trigger button in `AgentBar` and selects a layer
- **THEN** the layer MUST attach as a visible removable reference chip and include the `@layer` reference in the submitted turn payload up to 4 layers.
