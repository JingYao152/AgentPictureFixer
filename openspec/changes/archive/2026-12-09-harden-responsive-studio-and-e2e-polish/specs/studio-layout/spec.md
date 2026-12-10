## ADDED Requirements

### Requirement: Narrow-Viewport Collapsible Inspector Drawer
Below `900px` viewport width, the Inspector SHALL default to collapsed and open on demand via a `TopNav` toggle button (`aria-expanded`) as a right-aligned modal glass drawer (`role="dialog"`, `aria-modal="true"`, `z-50`). At `>= 900px`, the fixed 288px full-height Inspector without a toggle MUST remain unchanged.

#### Scenario: Inspector collapses into an overlay drawer on tablet/mobile viewports
- **GIVEN** the viewport width is `768px` (`< 900px`)
- **WHEN** the studio loads
- **THEN** the Inspector panel MUST be collapsed by default and `TopNav` MUST show an Inspector toggle button with `aria-expanded="false"`
- **WHEN** the user clicks the toggle button
- **THEN** the Inspector MUST open as a modal overlay drawer (`role="dialog"`, `aria-modal="true"`) and close cleanly on `Escape` or backdrop click

### Requirement: Collision-Free Narrow and Mobile Floating Islands
Below `768px`, `CompareFloatingIsland` and `TopNav` secondary controls SHALL compact to icon-only buttons with accessible `aria-label` attributes. Below `640px`, `BottomBar` SHALL anchor bottom-right while `CompareFloatingIsland` stays bottom-left without overlap. Below `600px`, `AgentBar` SHALL size fluidly within the viewport while keeping `14px` input text and `>= 56px` bottom clearance.

#### Scenario: Mobile viewport renders bottom islands and AgentBar without horizontal overflow
- **GIVEN** the viewport width is `390px` (`< 600px`)
- **WHEN** the studio renders in idle state
- **THEN** `AgentBar` MUST fit within `390px` with no horizontal overflow and at least `56px` clearance above the bottom controls
- **AND** `CompareFloatingIsland` (bottom-left) and `BottomBar` (bottom-right) MUST NOT overlap horizontally

### Requirement: Static Favicon Asset Hygiene
`frontend/index.html` SHALL declare `<link rel="icon" type="image/svg+xml" href="/favicon.svg" />` backed by `frontend/public/favicon.svg` so browser loads produce zero `/favicon.ico` 404 errors.

#### Scenario: Studio page loads without favicon 404
- **WHEN** the user loads any Studio route in a browser
- **THEN** the document head MUST include a valid `/favicon.svg` icon link and the built bundle MUST serve `/favicon.svg` with HTTP 200
