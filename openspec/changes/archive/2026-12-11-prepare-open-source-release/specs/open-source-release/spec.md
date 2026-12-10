# open-source-release Specification

## Purpose
Define the open-source repository readiness requirements for publishing AgentPictureFixer (AI Photo Studio) on GitHub.

## ADDED Requirements

### Requirement: Repository Licensing and Metadata
The repository MUST include a root `LICENSE` file and consistent MIT license and GitHub repository metadata in both `backend/pyproject.toml` (`license`, `[project.urls]`) and `frontend/package.json` (`license`, `repository`).

#### Scenario: Root license and package metadata are aligned
- **WHEN** a contributor inspects the repository root, `backend/pyproject.toml`, and `frontend/package.json`
- **THEN** `LICENSE` exists at the repository root, `backend/pyproject.toml` declares `license = "MIT"` and `[project.urls]`, and `frontend/package.json` declares `"license": "MIT"` and the GitHub `repository` URL

### Requirement: GitHub Community Health Files
The repository MUST include `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `.github/PULL_REQUEST_TEMPLATE.md`, and syntactically valid `.github/ISSUE_TEMPLATE/` YAML forms.

#### Scenario: Issue and PR templates are present and valid
- **WHEN** `.github/ISSUE_TEMPLATE/*.yml` and `.github/PULL_REQUEST_TEMPLATE.md` are validated
- **THEN** all YAML templates parse without error and structured bug report, feature request, security advisory redirect, and PR templates are available

### Requirement: Bilingual Documentation Entrypoints
The repository MUST provide both `README.md` and `README.en.md` with cross-links, quickstart instructions, license/contributing sections, and relative asset/document links that resolve to git-tracked files.

#### Scenario: Language switcher and tracked relative links resolve
- **WHEN** every relative Markdown link in `README.md`, `README.en.md`, and `CONTRIBUTING.md` is checked against `git ls-files`
- **THEN** `README.md` and `README.en.md` cross-link to each other and every referenced screenshot and document is tracked in git

### Requirement: Public Environment Template Hygiene
Environment templates (`.env.example` and `backend/.env.example`) MUST contain only generic placeholder secrets, public OpenAI-compatible endpoint examples, and public model identifiers, with no private local proxy URLs or real credentials.

#### Scenario: Environment templates contain no private proxy or secret values
- **WHEN** `.env.example` and `backend/.env.example` are audited
- **THEN** neither file contains `127.0.0.1:3425`, `antigravity/`, or live API keys

### Requirement: Clean-Environment Verification Gate
The default verification suite (`just verify`) MUST pass in a fresh clone or CI environment where optional CV dependencies (`--extra cv`) are not installed and `pnpm exec biome` is used via locked frontend dependencies.

#### Scenario: Backend tests skip optional CV tests cleanly when cv2 is absent
- **WHEN** `uv sync --frozen && uv run pytest` runs without `--extra cv`
- **THEN** tests requiring `cv2` skip cleanly via `pytest.importorskip("cv2")` and the test suite exits 0
