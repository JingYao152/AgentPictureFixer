# Live Agent Evaluation

Runs the agent behavior cases against the configured planning model, instead of replaying recorded fixtures. Use it after changing the planner prompt, tool schemas, or `PLANNER_MODEL`.

## Scope

- Executes the 22 cases whose expected behavior is a single-shot planner outcome: `plan`, `reply`, `unsupported`, and `clarify`.
- Reports the 5 `scripted_responses` ReAct cases as `skipped: offline-guardrail`. They assert code guardrails (iteration cap, repeated-action guard, async handoff), not model behavior, and remain covered by the offline suite.
- Does not write results back into `cases.json`; fixture refresh stays a manual step.

## Commands

```bash
just eval           # offline fixture replay, no network, part of `just verify`
just eval-live      # live run against the configured planning model
just eval-baseline  # write tests/eval/baseline.json from artifacts/eval/live-latest.json
```

`just eval-baseline` reads the latest report and does not call the model, so you can triage the report first and then record it.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PLANNER_MODEL` | `codex/gpt-6.1-sol` | Model measured by the live run |
| `EVAL_MAX_INVOCATIONS` | `120` | Hard invocation budget for one run |
| `EVAL_TIMEOUT_SECONDS` | `60` | Per-invocation timeout; SDK retries are disabled |

CLI equivalents: `--mode live`, `--max-invocations`, `--baseline`, `--from-report`.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | No regressions against the baseline; a missing baseline also exits 0 and is recorded as `baseline: none` |
| `1` | A required-category regression, or a baseline/model mismatch |
| `2` | Skipped: no planning model configured, or the endpoint probe failed |

## Baseline workflow

1. Run `just eval-live`.
2. Review `backend/artifacts/eval/live-latest.md`: every executed case, latency p50/p95, tool accuracy, and the failure list.
3. Triage failures. A case that represents an equally valid model behavior should be fixed in the case data; a case the model genuinely gets wrong must stay failed.
4. Run `just eval-baseline` and commit `backend/tests/eval/baseline.json`.
5. Later runs fail only when a case in `REQUIRED_CATEGORIES` moves from passed in the baseline to failed. Other failures are reported but do not block.

A baseline tied to a different model is rejected; re-record with `just eval-baseline` after switching `PLANNER_MODEL`.

## Known variance

- `confirm-background-swap`: the model may plan either `remove_background` followed by `replace_background` (two steps, requiring confirmation) or `replace_background` alone (single step, since that tool removes the background internally). The case declares both via `expected.alternatives`, so both valid plans pass without manual muting in `baseline.json`.
- `ambiguous-brighten`: the `layer_id` constraint accepts both the `active_layer` sentinel and the concrete active layer id (`layer_2`); the canvas context makes them equivalent.

## Credentials

Reports are written through a shared writer that rejects content matching a credential pattern. Live runs also install a log filter that redacts `sk-`, `nvapi`, and `Authorization` values before emission.

## Verified Record / Replay

To sync offline fixtures (`cases.json` / `cases/agent-modes.json`) with the live planning model safely:

```bash
just eval-record-dry  # run live eval, verify passing outcomes offline, preview diff without editing case files
just eval-record      # write artifacts/eval/recording-latest.json and promote verified passing fixtures
just eval-replay      # replay artifacts/eval/recording-latest.json completely offline
```

Promotion is gated per case: only passing, non-skipped, non-fallback outcomes that pass credential-leak checks and an offline round-trip validation are promoted. Failing or secret-bearing outcomes are rejected and leave existing fixtures untouched.
