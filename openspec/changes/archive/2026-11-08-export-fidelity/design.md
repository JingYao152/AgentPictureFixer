## Context

See `proposal.md` for motivation. Current constraints:

- `export.py` composites layers with pyvips using only `x`, `y`, `scale_x`, `scale_y`, and alpha.
- `LayerDocument` already stores `rotation`, `flip_x`, `flip_y`, `opacity`, `crop`, all 11 adjustments, and text-layer fields.
- The frontend WebGL shader is the visual source of truth for the 11 adjustments.
- Batch export reuses the same per-asset path.

## Goals / Non-Goals

**Goals:**

- Exported pixels match the canvas for transforms, opacity, adjustments, and text layers within a defined tolerance.
- Single and batch export share one rendering path.
- Fidelity is covered by automated tests.

**Non-Goals:**

- ICC color management, HDR, or wide-gamut output.
- PDF, SVG, or animated export.
- Pixel-perfect GPU emulation; a documented tolerance is acceptable.

## Decisions

### 1. One document renderer used by both export paths

Extract a `render_document(document, scale, format, quality)` function that walks layers in z-order and applies the full layer state. `export.py` and `export-batch` both call it.

### 2. Transform order matches the canvas

Apply in this order: crop → flip → rotate → scale → translate. The order must match the Konva node composition; the design records the order explicitly so future changes keep parity.

### 3. Adjustment math is implemented in pyvips and documented against the shader

Implement the 11 parameters with pyvips linear operations, lookup tables, and small convolutions where needed. Each parameter's formula is documented next to the GLSL equivalent so the two stay aligned.

- **Alternative:** render the export in a headless browser and screenshot the canvas. Rejected: heavy runtime, font and GPU variance, and poor batch throughput.
- **Alternative:** only apply adjustments client-side before upload. Rejected: export must work for persisted revisions without a live browser.

### 4. Opacity and text rendering

Multiply the layer alpha by `opacity` before compositing. Render text layers with pyvips/Pango using the configured font family, size, color, and position; bundle a fallback font so containerized exports do not silently drop text.

### 5. Fidelity tests use golden images with tolerance

Build fixed documents covering each transform and adjustment, render them, and compare against golden PNGs with a small per-channel tolerance. Tests also assert that a no-op document exports identically to its source.

## Risks / Trade-offs

- **GLSL and pyvips drift** → shared parameter documentation and tolerance tests; any formula change updates both.
- **Font availability in containers** → bundle fonts and fail loudly when a requested font is missing.
- **4x export of large canvases is memory-heavy** → cap output dimensions and stream/tile where possible.
- **Rotation interpolation differs from the browser** → document tolerance and use the same resampling kernel family.
- **Text metrics differ across platforms** → pin the font version used in tests and production.

## Migration Plan

1. Extract the renderer and route single export through it.
2. Add transform, opacity, and text support.
3. Add adjustment math and golden tests.
4. Switch batch export to the shared renderer.
5. Rollback is a code revert; no schema or API changes.

## Open Questions

- What tolerance is acceptable for high-frequency adjustments such as `sharpen` and `clarity`? Start with a conservative per-channel threshold and tighten after comparing real exports.

## Shader Parity Mapping

`backend/app/services/render_svc.py::apply_adjustments` mirrors the fragment
shader in `frontend/src/features/canvas/WebGLColorPipeline.ts`. Keep both in
sync when changing a formula.

| Parameter | GLSL | pyvips |
| --- | --- | --- |
| exposure | `rgb * pow(2.0, u_exposure)` | `rgb * 2**exposure` |
| temperature / tint | `r += temp*0.15 + tint*0.08; g -= tint*0.15; b -= temp*0.15 - tint*0.08` | same per-band offsets |
| contrast | `(rgb - 0.5) * (u_contrast + 1.0) + 0.5` | same |
| highlights / shadows | `smoothstep(0.5, 1.0, lum)` / `1.0 - smoothstep(0.0, 0.5, lum)` | `_smoothstep` |
| saturation | `mix(vec3(lum), rgb, u_saturation + 1.0)` | `_mix` |
| vibrance | `mix(vec3(lum), rgb, 1.0 + u_vibrance * (1.0 - (maxC - minC)))` | `_mix` with `maxpair` / `minpair` |
| sharpen | 4-neighbor high-pass `* u_sharpen * 2.0` | cross-kernel `conv` |
| clarity | ±2.5px high-pass `* u_clarity * max(0.0, 1.0 - abs(lum - 0.5) * 2.0)` | `gaussblur(2.5)` |
| vignette | `smoothstep(0.8, 0.35, dist * (v + 1.0))` / `mix(rgb, white, vig * -v * 0.5)` | `_smoothstep` / `_mix` |

Transform order is crop → flip → scale → rotate → translate, matching Konva's
`translate * rotate * scale` node matrix. Right-angle rotations use
`rot90` / `rot180` / `rot270`; other angles use `affine` with the same matrix.
