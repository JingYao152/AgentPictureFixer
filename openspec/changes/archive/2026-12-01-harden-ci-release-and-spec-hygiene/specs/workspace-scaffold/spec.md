## MODIFIED Requirements

### Requirement: Frontend Toolchain & React 19 Peer Dependency Alignment
The `frontend/` directory SHALL use `pnpm` with Node.js 22+ (explicitly declared via `"engines": { "node": ">=22.0.0" }` in `frontend/package.json`), Vite, React 19, TypeScript, and Tailwind CSS v4, with `react-konva`, `react`, and `react-dom` locked to strictly aligned minor versions to prevent `ReactKonvaCore` peer version conflicts.

#### Scenario: Frontend package configuration validation
- **WHEN** `pnpm install` and `pnpm tsc --noEmit` are executed in the `frontend/` directory
- **THEN** all packages MUST resolve without peer dependency mismatch warnings between React and Konva, and TypeScript type checking MUST pass.

#### Scenario: Frontend package configuration declares Node 22 engine and resolves cleanly
- **WHEN** `frontend/package.json` is inspected and `pnpm install && pnpm typecheck` are executed under Node 22+
- **THEN** `"engines.node"` MUST declare `">=22.0.0"`, all packages MUST resolve without peer dependency mismatch warnings between React and Konva, and TypeScript type checking MUST pass.

## REMOVED Requirements

### Requirement: Studio Canvas CSS Offsets
**Reason**: The `304px` right offset layout was superseded by the Apple HIG full-bleed floating-island canvas (`inset: 0` in `frontend/src/styles/apple-theme.css:136-138` and `.stitch/DESIGN.md:81`).

**Migration**: No code change required; full-bleed floating canvas layout is governed by `canvas-and-webgl` and `studio-layout`.
