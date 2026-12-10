## MODIFIED Requirements

### Requirement: Zoom Level Selector
The BottomBar SHALL consolidate zoom percentage display and preset selection (Fit, 50%, 100%, 200%) into a single custom Apple HIG glass dropdown trigger between the zoom-out (`-`) and zoom-in (`+`) controls, without rendering a duplicate zoom percentage indicator or a raw browser `<select>` element.

#### Scenario: User selects a preset zoom
- **WHEN** the user opens the BottomBar zoom selector and picks "100%"
- **THEN** `zoomTo(1.0)` MUST be called and the single percentage label MUST update to "100%"

#### Scenario: Non-preset zoom is active
- **WHEN** the viewport zoom is 73%
- **THEN** the BottomBar MUST show "73%" once inside the selector trigger and MUST NOT display a second duplicate "73%" label beside it

## ADDED Requirements

### Requirement: Non-Obstructive Provider Capability Disclosure
The editor SHALL disclose provider real/mock task routing through a compact status trigger placed inside the TopNav or Inspector AI header, expanding detailed task mappings only on user interaction. It MUST NOT render a persistent bottom-left floating card that overlaps the AgentBar composer or Compare button.

#### Scenario: Editor chrome has zero overlap with AgentBar
- **WHEN** the studio editor renders with provider capability data loaded
- **THEN** the bounding box of the provider capability control MUST NOT intersect the AgentBar composer or the Compare floating island

#### Scenario: Expanding provider capability details
- **WHEN** the user clicks the provider capability trigger
- **THEN** a glass popover MUST reveal the active profile and per-task real/mock provider mapping

### Requirement: Non-Obstructive Expanded Agent Drawer
On desktop viewports (≥ 900px), expanding the AgentBar conversation history or inline plan review card SHALL anchor the expanded panel to a non-centered side/corner dock with bounded width (≤ 380px) and height so the central canvas artboard remains visible while agent actions execute. Pressing Escape or clicking the collapse trigger SHALL collapse the panel back to the compact composer.

#### Scenario: Expanded plan does not cover canvas center on desktop
- **WHEN** the viewport width is ≥ 900px and the user expands the AgentBar conversation or views a pending plan
- **THEN** the expanded panel MUST render outside the horizontal center of the canvas artboard so the edited artwork remains observable

#### Scenario: Escape collapses expanded agent panel
- **WHEN** the expanded agent panel is open and the user presses Escape
- **THEN** the panel MUST collapse while preserving the composer input text

### Requirement: Custom Apple HIG Glass Select Controls
Interactive dropdown selectors in the studio editor (`BottomBar` zoom presets, `Inspector` blend mode, and `Inspector` text font family) SHALL use a unified custom glass popover select component supporting keyboard navigation (`ArrowUp`, `ArrowDown`, `Enter`, `Escape`) and accessible ARIA roles instead of unstyled native browser `<select>` popups.

#### Scenario: Changing blend mode with custom glass select
- **WHEN** the user activates the blend mode selector in the Inspector and chooses "Multiply" via mouse or keyboard
- **THEN** the custom glass option list MUST close and the active layer blend mode MUST update to `multiply`

### Requirement: Layer Row Thumbnail Previews
Each row in the Inspector Layers tab SHALL display a compact square preview thumbnail beside the layer name: raster layers MUST render a checkerboard-backed preview of their asset image with a clean fallback placeholder, and text layers MUST render a typographic badge reflecting the layer's font color.

#### Scenario: Raster and text layers display visual thumbnails
- **WHEN** a document contains at least one raster layer and one text layer and the user opens the Layers tab
- **THEN** the raster layer row MUST display an image preview thumbnail
- **AND** the text layer row MUST display a typographic icon badge

### Requirement: Canvas AI Processing Shimmer Feedback
While an asynchronous tool run is `queued` or `running`, the canvas stage SHALL render a non-interactive (`pointer-events: none`) shimmer scan overlay bounded to the artboard area. Under `prefers-reduced-motion: reduce`, the overlay SHALL degrade to a static subtle border pulse without sweeping animation.

#### Scenario: Shimmer appears during active AI task
- **WHEN** `activeTask.status` is `"queued"` or `"running"`
- **THEN** the canvas stage MUST display the non-interactive AI processing shimmer overlay over the artboard
- **AND** pointer interactions on the canvas MUST NOT be blocked by the overlay

#### Scenario: Shimmer clears when task settles
- **WHEN** `activeTask` completes, fails, or is cancelled
- **THEN** the shimmer overlay MUST be removed from the canvas stage
