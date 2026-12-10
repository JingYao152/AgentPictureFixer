## MODIFIED Requirements

### Requirement: Semantic theme tokens
All surfaces, text hierarchy, borders, shadows, warning feedback, elevated popovers, and accent colors SHALL derive from semantic theme tokens. The system SHALL provide a dark palette and a light palette, and the dark palette SHALL preserve the current dark appearance. In light appearance, warning text tokens MUST provide dark-amber contrast legible against light glass surfaces, and floating drawer/popover glass tokens MUST provide sufficient opacity (≥ 0.88) so underlying dark artwork does not wash out foreground text. Hardcoded per-component color values SHALL NOT be required to achieve either appearance.

#### Scenario: Both appearances render every page
- **WHEN** the user switches between light and dark
- **THEN** the authentication, workspace, editor, and settings pages MUST all render with legible text, visible borders, and correctly layered glass surfaces

#### Scenario: Dark appearance preserves current design
- **WHEN** the resolved appearance is dark
- **THEN** the rendered surfaces, text, borders, shadows, and accents MUST match the pre-change dark design

#### Scenario: Light appearance warning and floating drawer legibility
- **WHEN** the resolved appearance is light and a warning notice or expanded AgentBar/plan popover renders over a dark photograph
- **THEN** warning copy MUST use the high-contrast semantic warning token instead of raw bright yellow
- **AND** the popover surface MUST use the elevated opaque glass token so foreground text remains clearly legible
