# workspace-scaffold Specification

## Purpose

Defines the engineering foundation, directory layout, version control rules, code quality linters, and unified developer tooling for the AI Photo Agent Monorepo workspace.

## Requirements

### Requirement: Monorepo Directory Structure & Constitution
The workspace SHALL establish a segregated Monorepo structure comprising root documentation, `backend/`, and `frontend/` directories, with root-level and package-level `CLAUDE.md` constitution files enforcing Google Python Style, strict typing, and Apple HIG design tokens.

#### Scenario: Verify workspace directory layout
- **WHEN** an engineer or agent checks the project root
- **THEN** `ARCHITECTURE.md`, `CLAUDE.md`, `Justfile`, `docker-compose.yml`, `backend/`, and `frontend/` MUST exist with their respective configuration files.

### Requirement: Git Version Control and Comprehensive Ignore Rules
The repository SHALL be initialized with Git and provide a `.gitignore` file preventing build artifacts, dependencies, secrets, local storage, operating system artifacts, and large binary models from being committed.

#### Scenario: Untracked sensitive and build files are ignored
- **WHEN** virtual environments (`.venv`), Node dependencies (`node_modules`), environment files (`.env`), or model weights (`*.safetensors`, `*.onnx`) are generated
- **THEN** Git MUST NOT track these files or report them as unstaged changes.

### Requirement: Backend Python 3.13 Toolchain & Code Quality Guardrails
The `backend/` directory SHALL use `uv` for dependency management targeting Python 3.13+, configured with `pyproject.toml` enforcing Google Python Style, Ruff with `preview = true`, `flake8-type-checking` runtime evaluated base classes/decorators, and Pyright in `strict` type checking mode.

#### Scenario: Running backend lint and type checking
- **WHEN** running `uv run ruff check .` and `uv run pyright` in the `backend/` directory
- **THEN** the commands MUST execute successfully against configured rules without syntax or configuration errors.

### Requirement: Frontend Toolchain & React 19 Peer Dependency Alignment
The `frontend/` directory SHALL use `pnpm` with Node.js 22+ (explicitly declared via `"engines": { "node": ">=22.0.0" }` in `frontend/package.json`), Vite, React 19, TypeScript, and Tailwind CSS v4, with `react-konva`, `react`, and `react-dom` locked to strictly aligned minor versions to prevent `ReactKonvaCore` peer version conflicts.

#### Scenario: Frontend package configuration validation
- **WHEN** `pnpm install` and `pnpm tsc --noEmit` are executed in the `frontend/` directory
- **THEN** all packages MUST resolve without peer dependency mismatch warnings between React and Konva, and TypeScript type checking MUST pass.

#### Scenario: Frontend package configuration declares Node 22 engine and resolves cleanly
- **WHEN** `frontend/package.json` is inspected and `pnpm install && pnpm typecheck` are executed under Node 22+
- **THEN** `"engines.node"` MUST declare `">=22.0.0"`, all packages MUST resolve without peer dependency mismatch warnings between React and Konva, and TypeScript type checking MUST pass.

### Requirement: Local Development Infrastructure & Task Orchestration
The repository SHALL provide a `docker-compose.yml` for PostgreSQL 17 and Redis 7 and a `Justfile` defining standardized recipes for installing dependencies, running linters, generating API clients, and launching dev servers.

#### Scenario: Running unified just recipe checks
- **WHEN** running `just --list` in the repository root
- **THEN** recipes for `dev-backend`, `dev-frontend`, `check`, and `lint` MUST be displayed and ready for invocation.

### Requirement: Generic Showcase Sample Selection Without Secondary Lookup

`WorkspaceShowcaseSection` SHALL accept a generic item type `<T extends ShowcaseSampleItem>` and pass the exact `T` instance to `onLaunchSample`, eliminating secondary array lookups in `WorkspacePage`.

#### Scenario: Launch curated showcase sample
- **WHEN** a user clicks a sample card in `WorkspaceShowcaseSection`
- **THEN** `onLaunchSample` MUST receive the exact typed sample object from `samples` directly
