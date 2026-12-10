# Design System: AI Photo Studio
**Project ID:** Local-extracted (Not yet bound to remote Stitch workspace; bind via Stitch MCP `manage-design-system` / `upload-to-stitch` when publishing)
**Source of Truth:** Extracted from `frontend/src/styles/apple-theme.css`, `frontend/src/components/ui/`, and primary studio pages (`StudioEditorPage`, `WorkspacePage`, `BatchStudioPage`, `UsageDashboardPage`).

---

## 1. Visual Theme & Atmosphere

AI Photo Studio adopts an **Apple Pro Creative Suite** aesthetic inspired by **Pixelmator Pro (macOS/iPadOS)** and **visionOS**. The atmosphere is **quiet, tactile, precision-focused, and canvas-first**: the user's photograph always owns the visual stage while translucent frosted-glass chrome recedes into peripheral floating islands.

- **Mood & Density**: High-craft studio minimalism with tight, utilitarian tool controls (`11px–14px`) inside generous, airy frosted-glass containers (`backdrop-blur-2xl`).
- **Dual Theme**: Ships **Dark Pro Mode** as the default color-accurate editing environment (`color-scheme: dark`), paired with an **Apple Light Mode** (`:root[data-theme="light"]`) using soft iOS/macOS neutral grays and crisp specular borders.
- **Anti-Patterns (Strictly Avoided)**: No purple/neon AI gradients, no heavy opaque sidebars boxing in the editor canvas, no raw browser `<input type="range">` sliders, and no native unstyled `<select>` elements inside floating studio chrome.

---

## 2. Color Palette & Roles

### Dark Pro Mode (Default — `:root`)

| Descriptive Name | Value | CSS Token | Functional Role |
| :--- | :--- | :--- | :--- |
| **Obsidian Studio Void** | `#0F0F12` | `--color-canvas-bg` | Full-bleed editor canvas backdrop and page background |
| **Translucent Obsidian Header** | `rgba(15, 15, 18, 0.80)` | `--color-canvas-bg-translucent` | Sticky top bars (`StudioPageHeader`) on `/batch` and `/usage` |
| **Deep Charcoal Artboard** | `#18181B` | `--color-artboard-bg` | Canvas artboard stage and nested input wells |
| **Smoked Vibrancy Glass** | `rgba(28, 28, 32, 0.72)` | `--color-glass-surface` | Default floating islands, workspace cards, panel containers |
| **Elevated Frosted Slate** | `rgba(44, 44, 50, 0.78)` | `--color-glass-elevated` | Active toolbars (`SelectionToolbar`), modals, elevated cards |
| **Opaque-Tinted Popover Glass** | `rgba(24, 24, 28, 0.90)` | `--color-glass-popover` | Dropdowns (`GlassSelect`), context menus, tooltips |
| **Hairline Glass Rim** | `rgba(255, 255, 255, 0.09)` | `--color-glass-border` | Subtle 1px edge definition on floating glass islands |
| **Specular Glass Highlight** | `rgba(255, 255, 255, 0.16)` | `--color-glass-highlight` | Elevated island and popover rim light |
| **Ghost Interaction Fill** | `rgba(255, 255, 255, 0.06)` / `0.10` / `0.15` | `--color-surface-muted` / `-hover` / `-active` | Secondary controls, hover states, active segmented tabs |
| **Studio Alabaster Ink** | `#F5F5F7` | `--color-text-primary` | Primary headings, labels, active values |
| **Muted Silver Ink** | `rgba(235, 235, 245, 0.60)` | `--color-text-secondary` | Descriptions, metadata, inactive tabs |
| **Whisper Gray Ink** | `rgba(235, 235, 245, 0.35)` | `--color-text-tertiary` | Placeholders, keyboard hints, subtle counts |
| **Apple Pro System Blue** | `#0A84FF` | `--color-accent-blue` | Primary CTAs, active tool state, selection highlights |
| **Apple System Indigo** | `#5E5CE6` | `--color-accent-indigo` | AI/Agent secondary accents and gradient highlights |
| **Apple System Green** | `#30D158` | `--color-accent-green` | Success indicators, SAM Ready badge, completed runs |
| **Apple System Amber** | `#FFD60A` | `--color-accent-amber` | Warnings, simulated/mock provenance badges |
| **Apple System Red** | `#FF453A` | `--color-accent-red` | Destructive actions, failed runs, validation errors |

### Light Mode (`:root[data-theme="light"]`)

| Descriptive Name | Value | CSS Token | Functional Role |
| :--- | :--- | :--- | :--- |
| **Soft Quartz Canvas** | `#F2F2F7` | `--color-canvas-bg` | Light mode page & studio backdrop |
| **Cool Stone Artboard** | `#E5E5EA` | `--color-artboard-bg` | Light mode artboard surface |
| **Frosted Pearl Glass** | `rgba(255, 255, 255, 0.72)` / `0.88` / `0.92` | `--color-glass-surface` / `-elevated` / `-popover` | Floating vibrancy islands and popovers |
| **Graphite Primary Ink** | `#1C1C1E` | `--color-text-primary` | Primary typography on light surfaces |
| **Apple Classic Blue** | `#0071E3` | `--color-accent-blue` | Primary action accent on light surfaces |
| **Semantic Status Text** | `#15803D` / `#9A6700` / `#C81E1E` | `--color-success-text` / `-warning-text` / `-danger-text` | Accessible contrast status copy on light tinted pills |

---

## 3. Typography Rules

- **Font Stack**: Native Apple system stack — `-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Helvetica Neue", sans-serif` with `-webkit-font-smoothing: antialiased`.
- **Hierarchy & Scale**:
  - **Page / Modal Titles**: `16px–18px` (`text-base` / `text-lg`), `font-semibold`, `tracking-tight`.
  - **Section Headers & Card Titles**: `14px` (`text-sm`), `font-semibold`.
  - **Primary Controls, Inputs & Body**: `12px–14px` (`text-xs` / `text-sm`), `font-medium` for interactive buttons and tabs.
  - **Inspector Labels, Badges & Telemetry**: `10px–11px` (`text-[10px]` / `text-[11px]`), tabular alignment for numeric readouts.
- **Bilingual Parity (`zh-CN` & `en-US`)**: All chrome stays single-row without wrapping in both Chinese and English (`whitespace-nowrap`, TopNav height `< 56px`).

---

## 4. Component Stylings & Motion Physics

- **Motion Physics (`APPLE_SPRING`)**: `{ type: "spring", stiffness: 380, damping: 32, mass: 0.8 }`.
- **Atomic UI Primitives (`frontend/src/components/ui/`)**:
  - `GlassIsland`: Rounded `18px` (`--radius-island`), `backdrop-blur-2xl`, `default | elevated | popover` tiers.
  - `StudioPageHeader`: Sticky translucent `h-16` header with back-to-workspace link, title icon, and right action slot.
  - `StatusPill`: Semantic pill (`neutral | info | success | warning | danger`) mapped to `--color-*-surface/text/border`.
  - `ScrubberSlider`: Bipolar center-zero slider (`double-click` reset, `Shift`-drag `0.005` micro-stepping).
  - `GlassSelect`: Custom `combobox`/`listbox` glass dropdown.
  - `ConfirmDialog`: Centered `<dialog>` over `--color-backdrop`.

---

## 5. Layout Principles & Modular Surface Architecture

- **Editor Core (`/editor/:sessionId`)**: Full-bleed canvas with 4 floating islands (`TopNav`, `Toolbox`, `Inspector`, bottom dock with `AgentBar`), modular `SplitCompareOverlay`, `PostSelectionBar`, `EditorToastBanner`, `VersionConflictModal`, and responsive breakpoints (`900px` / `600px`).
- **Workspace (`/workspace`)**: Sticky top bar, quick create/upload, portfolio showcase, `MarketingTemplatesSection` (+ `MarketingTemplateModal` & `CustomTemplateModal`), and modular `SessionCard` grid.
- **Batch Studio (`/batch`)**: `StudioPageHeader` + 2-column layout composed of `BatchUploadSection`, `BatchPipelineConfigSection` (with marketing template preset selector), and `BatchProgressPanel`.
- **Usage & Cost Dashboard (`/usage`)**: `StudioPageHeader` with `7d`/`30d`/`90d` switcher + `UsageKpiGrid` + `UsageDailyChart` + tool/source breakdown and recent runs table.
