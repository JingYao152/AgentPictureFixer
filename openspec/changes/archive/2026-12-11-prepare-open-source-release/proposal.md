# Change Proposal: Prepare Open-Source Release for GitHub

## Why
AgentPictureFixer (AI Photo Studio) currently has no local Git remote, no `LICENSE`, no community health files (`CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, GitHub issue/PR templates), and only a Chinese `README.md`. In addition, a pre-release audit surfaced three concrete blockers for public contributors and CI:
1. `backend/tests/test_local_cv_adapter.py::test_background_repair_fills_the_subject_footprint` calls `pytest.importorskip("numpy")` without skipping when optional `cv2` (`--extra cv`) is absent, causing `uv sync --frozen && uv run pytest` to fail in clean clones and GitHub Actions CI.
2. `docs/interview/` is private and must not be open-sourced; its earlier commits remain in local git history and `openspec/specs/interview-evidence-pack/spec.md` still mandates `docs/interview/` coverage.
3. `.env.example` and `backend/.env.example` still reference a local private proxy (`http://127.0.0.1:3425/v1`) and private model names (`antigravity/...`), and `Justfile` uses `npx @biomejs/biome` instead of the pinned `pnpm exec biome`.

## What Changes
- **Licensing & Package Metadata**: Add root `LICENSE` (MIT License, copyright 2026 JingYao152) and align `backend/pyproject.toml` (`license = "MIT"`, `[project.urls]`) and `frontend/package.json` (`license`, `repository`).
- **GitHub Community Health & Templates**: Add `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/` (`bug_report.yml`, `feature_request.yml`, `config.yml`), and `.github/PULL_REQUEST_TEMPLATE.md`.
- **Bilingual README & Tracked-Link Audit**: Add `README.en.md` (full English README) and update `README.md` with status badges, English/Chinese switcher, Contributing, and License sections; verify all relative links resolve to git-tracked files.
- **Clean-Environment CI & Env Hygiene**: Guard `test_background_repair_fills_the_subject_footprint` with `pytest.importorskip("cv2")`, replace local private proxy/model defaults in `.env.example` and `backend/.env.example` with generic OpenAI-compatible placeholders, and switch `Justfile` Biome commands from `npx @biomejs/biome` to `pnpm exec biome`.
- **Private Interview Notes Exclusion (`interview-evidence-pack`)**: Remove the private `docs/interview/` documentation requirements from `interview-evidence-pack` while preserving `just verify` and `just smoke` requirements, and document the pre-push history sanitization requirement so `docs/interview/` is never published to GitHub.

## Impact
- Affected capabilities: `open-source-release` (new), `interview-evidence-pack` (modified)
- Affected files: `LICENSE`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `README.md`, `README.en.md`, `.github/ISSUE_TEMPLATE/*`, `.github/PULL_REQUEST_TEMPLATE.md`, `.env.example`, `backend/.env.example`, `backend/pyproject.toml`, `frontend/package.json`, `Justfile`, `backend/tests/test_local_cv_adapter.py`
