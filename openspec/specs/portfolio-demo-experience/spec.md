# portfolio-demo-experience Specification

## Purpose

Provides zero-friction portfolio showcase entry points—curated built-in photo templates, quick prompt chips, an opt-in one-click demo sign-in, and up-to-date repository showcase documentation—so reviewers can experience the studio's editing and agent workflows immediately.

## Requirements

### Requirement: Built-in showcase sample templates on the workspace
The workspace SHALL present 3 curated built-in sample photo cards (portrait lighting, product scene editing, and cinematic night grading) without marketing prose. Selecting a sample card SHALL upload the bundled sample image through the standard asset pipeline, create a new edit session initialized with that image, and navigate directly to the editor.

#### Scenario: Launch a showcase sample session
- **WHEN** an authenticated user clicks one of the 3 sample template cards on the workspace
- **THEN** the studio MUST create a new session preloaded with that sample photo as its base raster layer
- **AND** it MUST navigate to the editor for that session without requiring manual file upload

#### Scenario: Sample launch failure recovers cleanly
- **WHEN** uploading a sample image or creating the session fails
- **THEN** the workspace MUST display a localized error message and restore the sample cards to an interactive state

### Requirement: Quick prompt suggestion chips in the editor
When an editor session has no conversation messages yet and no task is actively running, the AgentBar SHALL present up to 3 concise, localized clickable prompt chips above the composer. Clicking a chip SHALL submit that prompt through the standard agent turn flow.

#### Scenario: Empty conversation shows prompt chips
- **WHEN** a user opens an editor session with an empty conversation history
- **THEN** the AgentBar MUST display clickable localized prompt chips
- **WHEN** the user clicks one of the chips
- **THEN** the studio MUST submit that prompt to the agent using the active execution mode

#### Scenario: Prompt chips hide once conversation starts
- **WHEN** at least one conversation message exists or a turn is being submitted
- **THEN** the empty-state prompt chips MUST NOT occupy space above the composer

### Requirement: Repository showcase README and synchronized interview evidence
The repository root SHALL provide a `README.md` presenting the hybrid execution architecture, polished studio screenshots, local quickstart commands, quality gate command (`just verify`), and a direct index to `docs/interview/index.md`. The interview evidence index and cards SHALL reflect the actual implemented tool count (28 `ToolSpec`s) and shipped capabilities including containerized deployment, MCP server, BYOK provider settings, PSD interop, and concurrency hardening.

#### Scenario: Reviewer opens repository root
- **WHEN** a reviewer inspects the repository root `README.md`
- **THEN** the document MUST contain the architecture overview, verified quickstart and `just verify` commands, current studio screenshots, and links to `docs/interview/index.md`

#### Scenario: Interview documentation matches codebase state
- **WHEN** a reviewer checks `docs/interview/index.md`
- **THEN** every listed tool count, deployment status, and capability reference MUST match the verified codebase state
