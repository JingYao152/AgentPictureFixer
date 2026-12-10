# workspace-scaffold Delta Specification

## MODIFIED Requirements

### Requirement: Studio Canvas CSS Offsets (MODIFIED)
The `.studio-canvas` CSS class SHALL use updated offsets to account for the new Inspector panel width of 288px and the revised bottom bar clearance.

**Updated content:**
```css
.studio-canvas {
  top: 72px;
  right: 304px;   /* 288px panel + 16px gap, was 352px */
  bottom: 126px;
  left: 80px;
}
```

#### Scenario: Canvas uses full available space
- **WHEN** the viewport is ≥ 900px wide
- **THEN** the canvas right edge MUST be offset 304px from the viewport right, clearing the 288px Inspector panel plus the 16px gutter
- **AND** the canvas MUST NOT overlap the Inspector or BottomBar at any zoom level
