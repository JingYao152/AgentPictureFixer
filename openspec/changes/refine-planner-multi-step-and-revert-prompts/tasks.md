# Tasks

- [x] Diagnose `multi-decompose-and-scale` and `single-revert-revision` failures on `qwen-token-plan/qwen3.8-flash`
- [x] Author OpenSpec proposal and delta spec in `openspec/changes/refine-planner-multi-step-and-revert-prompts/`
- [x] Refine `PLANNER_SYSTEM_PROMPT` and multi-turn `ToolMessage`/deduplication handling in `backend/app/agent/planner.py`
- [x] Add unit tests in `backend/tests/test_planner.py` for derived-layer prompt rules, UUID hygiene, revert boundary, `ToolMessage` acknowledgements, and `None`-parameter deduplication
- [x] Run full live evaluation (`--mode live --record-fixtures --update-baseline`) and verify 22/22 pass rate (zero regression on prior 20 passing cases)
- [x] Verify `--mode replay`, `--mode offline` (27/27), `pytest tests/eval -v`, and `check_credentials`
- [x] Remove temporary `backend/.env`, run `ruff format --check`, `ruff check .`, `pyright`, full offline `pytest`, and independent read-only code review (`VERDICT: ZERO_P0_P1`)
- [x] Commit on `gemini/fix/planner-eval-22of22`, release all collab leases, and report `kind="done"`
