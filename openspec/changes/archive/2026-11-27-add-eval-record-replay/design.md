# Design: Verified Eval Record & Replay (`add-eval-record-replay`)

## Context

`backend/tests/eval/` already separates:
- `models.py`: `EvalCase`, `EvalSet`
- `live.py`: `LiveOutcome`, `run_live_case`, `InvocationCounter`
- `runner.py`: `load_eval_sets`, `run_eval_set`, `run_live_eval_set`, `evaluate_case`
- `report.py`: `build_report`, `write_reports`, credential pattern detection

## Decisions

1. **Dedicated `backend/tests/eval/record.py` module**:
   - Define frozen Pydantic models `RecordedCaseEntry` and `EvalRecording` (`version`, `model`, `recorded_at`, `entries`).
   - `verify_and_build_patch(case, outcome, live_result)`:
     - Rejects skipped cases (`live_result.skipped_reason is not None`), failed live cases (`not live_result.passed`), clarify fallback (`outcome.used_fallback`), empty `plan` steps, empty `reply`/`clarify` text, and any credential pattern match (`sk-`, `nvapi-`, `Bearer `).
     - Builds a candidate copy of `EvalCase` with updated `fixture` / `reply_fixture` and runs it through `run_eval_set` (offline single-case round-trip) to guarantee the promoted fixture actually passes offline!
   - `apply_recording_to_case_files(recording, case_paths, dry_run=False)`:
     - Iterates each JSON file in `case_paths`, updates only matching cases' `fixture` and `reply_fixture`, preserves all other fields and case ordering, and writes back with `json.dumps(..., indent=2, ensure_ascii=False) + "\n"` unless `dry_run=True`.
   - `replay_recording(eval_set, recording)`:
     - Applies recorded entries in memory to a cloned `EvalSet` and runs `run_eval_set` completely offline.
2. **CLI & Justfile ergonomics**:
   - Extend `--mode` to `("offline", "live", "replay")`.
   - Add `--record-fixtures`, `--dry-run`, and `--recording <path>` to `tests/eval/__main__.py`.
   - Add `just eval-record`, `just eval-record-dry`, and `just eval-replay` recipes.
