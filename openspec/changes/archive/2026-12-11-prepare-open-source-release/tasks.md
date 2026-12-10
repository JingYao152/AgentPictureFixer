# Tasks: Prepare Open-Source Release for GitHub

## 1. Licensing & Package Metadata
- [x] 1.1 Create root `LICENSE` (MIT License, copyright 2026 JingYao152).
- [x] 1.2 Add `license = "MIT"` and `[project.urls]` to `backend/pyproject.toml` and `license` + `repository` to `frontend/package.json`. Verify with `cd backend && uv run ruff check .` and `cd frontend && pnpm typecheck`.

## 2. GitHub Community Health & Templates
- [x] 2.1 Create `CONTRIBUTING.md` covering dependency install (`uv sync --frozen`, `pnpm install --frozen-lockfile`), local setup (`just`), OpenSpec change workflow, `just verify` quality gates, and PR expectations.
- [x] 2.2 Create `CODE_OF_CONDUCT.md` (Contributor Covenant v2.1) and `SECURITY.md` (private vulnerability reporting & BYOK/credential handling guidance).
- [x] 2.3 Create `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/ISSUE_TEMPLATE/config.yml`, and `.github/PULL_REQUEST_TEMPLATE.md`, and verify YAML validity.

## 3. Bilingual README, Env Templates & Clean-Environment Fixes
- [x] 3.1 Update `README.md` with badges, `中文 | English` switcher, Contributing section, and License section.
- [x] 3.2 Create `README.en.md` with full English parity (overview, features, architecture, screenshots, quickstart, verification, docs index, contributing, license).
- [x] 3.3 Replace local private proxy/model defaults (`127.0.0.1:3425`, `antigravity/...`) in `.env.example` and `backend/.env.example` with generic OpenAI-compatible placeholders.
- [x] 3.4 Guard `backend/tests/test_local_cv_adapter.py::test_background_repair_fills_the_subject_footprint` with `pytest.importorskip("cv2")` and switch `Justfile` Biome commands to `pnpm exec biome`.
- [x] 3.5 Add delta spec for `interview-evidence-pack` removing private `docs/interview/` requirements.

## 4. Verification & Hygiene Audit
- [x] 4.1 Verify all relative links in `README.md`, `README.en.md`, and `CONTRIBUTING.md` resolve to git-tracked files (`git ls-files --error-unmatch`) and validate `.github/ISSUE_TEMPLATE/*.yml` YAML syntax.
- [x] 4.2 Run `openspec validate prepare-open-source-release --no-interactive` and `openspec validate --all --no-interactive`.
- [x] 4.3 Run `just verify` (Ruff, Pyright, Biome, TypeScript, backend pytest, frontend Vitest, offline eval) and confirm 0 failures.
- [x] 4.4 Run a tracked-file secret, local-path, and private-proxy audit and confirm `git status` is clean on the worktree branch.
