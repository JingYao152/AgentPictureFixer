## Purpose

Defines the client-side multi-layer canvas workspace with high-performance viewport navigation, non-destructive layer rendering, and an offscreen WebGL2 60FPS color adjustment pipeline.

## ADDED Requirements

### Requirement: Apple HIG Floating Vibrancy Workspace Layout
The interface SHALL render a full-bleed dark canvas background (`#0F0F12`) overlaid with four floating glass vibrancy islands (`TopNav`, `Toolbox`, `Inspector`, `BottomBar`). Each island MUST feature translucent frosted glass styling (`backdrop-blur-2xl bg-zinc-900/75 border border-white/10`) and transition smoothly using Apple physics springs (`{ type: "spring", stiffness: 380, damping: 32, mass: 0.8 }`).

#### Scenario: Viewport glass islands display
- **WHEN** the editor workspace loads with an active edit session
- **THEN** all four floating islands MUST appear in their docked quadrants without occluding the primary canvas area, maintaining translucent glass aesthetics.

#### Scenario: Interactive tool switching
- **WHEN** the user selects a tool from the floating Toolbox (such as Select, Hand, or Zoom)
- **THEN** the workspace MUST update the active tool indicator and adjust the cursor style accordingly.

### Requirement: Konva Multi-Layer Canvas Viewport and Transformation
The system SHALL render the `LayerDocument` tree using a Konva Stage and Layer hierarchy, supporting continuous zooming from 10% to 3200% centered on the cursor position, pan translation via mouse drag or Spacebar hold, active layer selection, bounding box transform controls (scale, rotation, drag), and high-DPI Retina resolution calibration (`pixelRatio = window.devicePixelRatio`).

#### Scenario: Smooth cursor-centered zoom
- **WHEN** the user scrolls the mouse wheel or pinches the trackpad over the canvas
- **THEN** the canvas MUST scale smoothly between 0.1x and 32.0x, anchoring the zoom point directly under the user's cursor.

#### Scenario: Panning and spacebar hand tool
- **WHEN** the user holds the Spacebar key and drags with the mouse, or drags with middle mouse button
- **THEN** the viewport MUST translate smoothly across the workspace without triggering layer element drag operations.

#### Scenario: Layer node transform and selection
- **WHEN** the user clicks an unlocked layer in the viewport or layer list
- **THEN** the system MUST mark the layer as `active_layer_id`, display bounding box transform handles, and reflect live position/scale/rotation changes in the document state.

### Requirement: Offscreen WebGL2 Real-Time Color Adjustment Pipeline
The system SHALL process raster layers through an offscreen WebGL2 canvas using a custom GLSL fragment shader that adjusts all 11 non-destructive color parameters (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `sharpen`, `clarity`, `vignette`). The shader execution MUST achieve 60FPS render latency and bridge the rendered WebGL canvas directly as a texture into the `<KonvaImage image={webglCanvas} />` node.

#### Scenario: Real-time 11-parameter shader color rendering
- **WHEN** the user modifies any of the 11 color adjustment parameters
- **THEN** the offscreen WebGL2 pipeline MUST execute the GLSL shader with the updated uniforms, render the modified pixels in real-time, and notify Konva to redraw the layer texture.

#### Scenario: Shader parameter reset and clamping
- **WHEN** a user triggers `reset_color` or sets a parameter
- **THEN** all 11 parameters MUST reset to 0.0 or stay clamped within their allowed bounds without inducing shader compilation errors or texture tearing.

### Requirement: Precision ScrubberSlider Controls
The adjustment inspector SHALL provide custom ScrubberSlider components featuring a central zero resting mark, double-click to reset, Shift-key micro-stepping (0.01 precision), and drag scrubbing without using raw browser `<input type="range">` elements.

#### Scenario: Micro-stepping and center snapping
- **WHEN** the user drags a slider near the zero point
- **THEN** the slider MUST subtly snap to 0.0, and holding the Shift key MUST reduce the scrub rate for fine-grained tuning.

#### Scenario: Double click reset
- **WHEN** the user double-clicks any ScrubberSlider track or label
- **THEN** the associated color parameter MUST instantly reset to its default value (0.0) with spring animation.

### Requirement: Client-Side Document Mutation and History Stack
The workspace SHALL execute all 12 `SYNC_DOCUMENT` operations (crop, flip, rotate, scale, move, color adjustments, opacity, visibility, reordering, deletion) in-memory in less than 20ms, maintain a branchable revision history enabling instantaneous `⌘Z` (undo) and `⇧⌘Z` (redo), and support hold-to-compare original document state.

#### Scenario: Instantaneous undo and redo
- **WHEN** the user presses `⌘Z` (or clicks Undo) after making adjustments
- **THEN** the document state MUST immediately revert to the prior revision snapshot, and pressing `⇧⌘Z` (or clicking Redo) MUST restore the undone state.

#### Scenario: Hold-to-compare original view
- **WHEN** the user presses and holds the Compare key (or button)
- **THEN** the viewport MUST temporarily render Revision 0 (the original unedited state), and releasing the key MUST immediately restore current adjustments.

### Requirement: Progressive Asset Rendering with BlurHash
When loading raster assets for layers, the canvas SHALL render the decoded low-resolution BlurHash placeholder image immediately while the full-resolution asset image is being fetched asynchronously.

#### Scenario: BlurHash progressive transition
- **WHEN** a session or layer containing an asset with a `blurhash` string is rendered
- **THEN** the canvas MUST decode and display the BlurHash image placeholder instantly, and cross-fade to the full asset once loaded.
