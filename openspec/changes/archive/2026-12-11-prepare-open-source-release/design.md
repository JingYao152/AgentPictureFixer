# Design: Open-Source Release Preparation

## Context
The repository (`AgentPictureFixer`) is developed in an isolated-worktree OpenSpec workflow and is being prepared for public release on GitHub under `JingYao152/AgentPictureFixer`.

## Decisions
1. **License Choice — MIT**: Matches the existing OpenSpec skill licensing and standard permissive open-source defaults for Python/TypeScript full-stack projects. Copyright holder: `JingYao152`.
2. **Bilingual Documentation (`README.md` + `README.en.md`)**: Keep `README.md` in Chinese with a top language switcher (`中文 | [English](README.en.md)`), badges, Contributing, and License sections, and provide a full-parity `README.en.md` for international contributors.
3. **Community Health Files**: Follow GitHub's standard community profile checklist (`LICENSE`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md`).
4. **Private `docs/interview/` Exclusion**: `docs/interview/` is excluded from the public repository.
   - Update `interview-evidence-pack` spec via delta to remove private interview-doc requirements while retaining `just verify` and `just smoke`.
   - Never rewrite history automatically inside the worktree; before pushing `main` to GitHub, sanitize history (e.g., `git filter-repo --invert-paths --path docs/interview` on a clean publish clone, or an orphan initial public commit) so `docs/interview/` never enters the public remote.
5. **Clean-Environment & Env Template Hygiene**:
   - Guard optional-CV tests with `pytest.importorskip("cv2")` so `uv sync --frozen && uv run pytest` passes without `--extra cv` in CI and fresh contributor clones.
   - Replace local private proxy (`http://127.0.0.1:3425/v1`) and private model identifiers (`antigravity/...`) in `.env.example` and `backend/.env.example` with generic OpenAI-compatible placeholders.
   - Use `pnpm exec biome` in `Justfile` to match `.github/workflows/ci.yml` and avoid interactive `npx` downloads.
6. **No Remote Push Without Explicit Confirmation**: All preparation changes are committed and verified inside the isolated worktree; archiving, merging to `main`, history sanitization, creating the GitHub repo, and pushing remain gated on maintainer confirmation.
