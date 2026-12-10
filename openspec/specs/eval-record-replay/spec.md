# eval-record-replay Specification

## Purpose
Defines deterministic record-and-replay evaluation fixtures and live benchmark runners for verifying agent planning and tool-calling quality.

## Requirements

### Requirement: Verified Fixture Promotion Gate

When recording fixtures from live agent evaluation outcomes, the recorder SHALL promote an outcome into the originating case file only when the case passed live evaluation, was not skipped, contains no credential-like secrets, did not rely on clarify fallback, and passes an offline round-trip check. Rejected outcomes MUST leave the existing fixture untouched and be reported with a rejection reason.

#### Scenario: Passing plan case updates fixture cleanly
- **WHEN** a live `plan` case passes with valid tool calls and passes offline round-trip verification
- **THEN** the recorder MUST update that case's `fixture` field and report it in `updated_case_ids`

#### Scenario: Failing or credential-bearing outcome is rejected
- **WHEN** a live case fails assertions or contains a secret token pattern such as `sk-...`
- **THEN** the recorder MUST reject promotion, leave the existing case file fixture unchanged, and include the case in `rejected_cases`

### Requirement: Dry-Run Preview and Deterministic Case Formatting

The CLI SHALL support `--record-fixtures --dry-run` to report which cases would be updated, unchanged, skipped, or rejected without modifying `cases.json` or `cases/agent-modes.json`.

#### Scenario: Dry-run reports updates without disk writes
- **WHEN** `--mode live --record-fixtures --dry-run` is executed
- **THEN** the recorder MUST output the promotion summary while leaving all source case JSON files byte-for-byte unchanged

### Requirement: Portable Recording Snapshot and Offline Replay

The recorder SHALL write a redacted recording snapshot JSON (`recording-latest.json`) containing model metadata and recorded outcomes, and the CLI SHALL support `--mode replay --recording <path>` to evaluate that snapshot completely offline without calling any external LLM.

#### Scenario: Replay a saved recording offline
- **WHEN** `python -m tests.eval --mode replay --recording <snapshot.json>` runs with no live LLM configured
- **THEN** the runner MUST evaluate all recorded cases offline, write `replay-latest.json` and `replay-latest.md`, and exit `0` when all recorded cases pass
