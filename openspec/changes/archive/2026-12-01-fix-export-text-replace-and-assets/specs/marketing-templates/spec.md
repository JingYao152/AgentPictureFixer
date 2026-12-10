## ADDED Requirements

### Requirement: Dual-Axis Brand Kit Logo Bounding in Marketing Templates
When applying a custom marketing template bound to a Brand Kit with a logo, the backend SHALL scale the logo proportionally within both maximum width (`12%` of `canvas_width`) and maximum height (`12%` of `canvas_height`) bounds so tall logos cannot overflow the canvas vertically.

#### Scenario: Tall vertical Brand Kit logo stays within canvas height bound
- **WHEN** a user applies a template bound to a Brand Kit whose logo has a `1:4` tall aspect ratio onto a `1200×628` canvas
- **THEN** the placed logo layer's rendered height MUST NOT exceed `628 * 0.12` while preserving aspect ratio.
