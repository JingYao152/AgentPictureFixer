# Tasks: Verified Eval Record & Replay (`add-eval-record-replay`)

## 1. Record & Replay Engine
- [x] 1.1 Create `backend/tests/eval/record.py` with `RecordedCaseEntry`, `EvalRecording`, `RecordSummary`, verified promotion gate (including offline round-trip check and secret redaction guard), deterministic case-file updater (`dry_run` support), snapshot read/write, and offline `replay_recording`.
- [x] 1.2 Extend `backend/tests/eval/runner.py` (if needed) to return or expose live outcomes alongside `CaseResult` for recording without duplicating model invocations.
- [x] 1.3 Extend `backend/tests/eval/__main__.py` with `--mode replay`, `--record-fixtures`, `--dry-run`, and `--recording` flags.

## 2. Tooling, Docs, and Tests
- [x] 2.1 Add `eval-record`, `eval-record-dry`, and `eval-replay` recipes in `Justfile` and update `docs/live-agent-evaluation.md`.
- [x] 2.2 Add comprehensive unit tests in `backend/tests/eval/test_record_replay.py` covering verified promotion, failing/secret/fallback rejection, `--dry-run`, and `--mode replay` CLI round-trip.

## 3. Verification
- [x] 3.1 Run `ruff check`, `pyright`, and `pytest tests/eval` to verify zero regressions.
