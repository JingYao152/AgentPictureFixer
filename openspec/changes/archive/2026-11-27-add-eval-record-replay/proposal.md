# Proposal: Verified Eval Record & Replay (`add-eval-record-replay`)

## Why

`docs/live-agent-evaluation.md` documents an explicit engineering gap: when the planner system prompt or tool schemas evolve, the offline fixtures in `backend/tests/eval/cases.json` and `cases/agent-modes.json` can lag behind real model behavior and must be manually edited. Without a verified record/replay loop, updating fixtures is error-prone and risks committing invalid or credential-leaking outputs.

## What Changes

- Add `backend/tests/eval/record.py` implementing verified fixture recording and portable replay snapshots:
  - Promote a live model outcome into `cases.json` / `cases/agent-modes.json` ONLY when the live case passes, is not skipped, passes credential-redaction checks, avoids clarify fallback, and passes an offline round-trip validation check.
  - Save a portable redacted recording snapshot (`backend/artifacts/eval/recording-latest.json`) capturing live outcomes by `case_id` and `model`.
  - Support replaying any saved recording snapshot offline (`--mode replay --recording <path>`) through the full offline evaluation runner and report generator.
- Extend `backend/tests/eval/__main__.py` with `--record-fixtures`, `--dry-run`, `--mode replay`, and `--recording`, and expose `eval-record`, `eval-record-dry`, and `eval-replay` recipes in `Justfile`.
- Update `docs/live-agent-evaluation.md` and add unit tests in `backend/tests/eval/test_record_replay.py`.

## Impact

- **Backend tests & tooling**: New `tests/eval/record.py` and `tests/eval/test_record_replay.py`, updates to `tests/eval/__main__.py`, `tests/eval/runner.py` (if needed), `Justfile`, and `docs/live-agent-evaluation.md`. No production runtime or database changes.
