"""Verified fixture recording and offline replay for agent behavior evaluation."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel, ConfigDict, Field

from tests.eval.report import CredentialLeakError, check_credentials
from tests.eval.runner import CaseResult, fixture_planner, run_case, skipped_result

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.eval.live import LiveOutcome
    from tests.eval.models import EvalCase, EvalSet


class RecordedCaseEntry(BaseModel):
    """Single verified model outcome recorded for offline replay or fixture sync."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, description="Stable evaluation case identifier")
    mode: str = Field(
        description="Observed planner mode (plan, reply, unsupported, clarify)"
    )
    fixture: list[dict[str, Any]] | None = Field(
        default=None, description="Recorded tool calls for plan cases, else null"
    )
    reply_fixture: str | None = Field(
        default=None,
        description="Recorded text reply for reply/clarify/unsupported cases",
    )


class EvalRecording(BaseModel):
    """Portable, credential-checked recording snapshot of a live eval run."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, description="Evaluation set version")
    model: str = Field(
        default="", description="Planning model that produced the snapshot"
    )
    recorded_at: str = Field(description="UTC ISO-8601 recording timestamp")
    entries: dict[str, RecordedCaseEntry] = Field(
        default_factory=lambda: dict[str, RecordedCaseEntry](),
        description="Verified recorded entries keyed by case_id",
    )


class RecordSummary(BaseModel):
    """Summary of verified fixture promotion outcomes."""

    model_config = ConfigDict(extra="forbid")

    updated_case_ids: list[str] = Field(default_factory=list)
    unchanged_case_ids: list[str] = Field(default_factory=list)
    skipped_case_ids: list[str] = Field(default_factory=list)
    rejected_cases: dict[str, str] = Field(default_factory=dict)
    dry_run: bool = False


def verify_outcome_for_recording(
    case: EvalCase,
    outcome: LiveOutcome,
    live_result: CaseResult,
) -> tuple[RecordedCaseEntry | None, str | None]:
    """Gate one live outcome before it may be recorded or promoted to a fixture.

    Args:
        case: Evaluation case definition.
        outcome: Live model outcome captured during evaluation.
        live_result: Evaluation result produced from the live outcome.

    Returns:
        Tuple of `(entry, None)` on acceptance or `(None, reason)` on rejection.
    """
    if live_result.status == "skipped":
        return None, f"skipped ({live_result.skipped_reason or 'ineligible'})"
    if not live_result.passed:
        reason = "; ".join(live_result.failures) or "live evaluation failed"
        return None, f"live failed: {reason}"
    if outcome.used_fallback:
        return None, "clarification used deterministic fallback"

    expected_mode = case.expected.mode
    new_fixture: list[dict[str, Any]] | None = None
    new_reply: str | None = None

    if expected_mode == "plan" and case.expected.error is None:
        if not outcome.steps:
            return None, "plan outcome contained no steps"
        new_fixture = [dict(step) for step in outcome.steps]
    elif expected_mode in {"reply", "clarify"}:
        cleaned = outcome.reply_text.strip()
        if not cleaned:
            return None, f"{expected_mode} outcome reply_text was empty"
        new_fixture = None
        new_reply = cleaned
    elif expected_mode == "unsupported" or case.expected.error is not None:
        new_fixture = None
        cleaned = outcome.reply_text.strip()
        new_reply = cleaned or None
    else:
        return None, f"unsupported recording mode: {expected_mode}"

    entry = RecordedCaseEntry(
        case_id=case.case_id,
        mode=outcome.mode,
        fixture=new_fixture,
        reply_fixture=new_reply,
    )

    try:
        check_credentials(
            json.dumps(entry.model_dump(mode="json"), ensure_ascii=False),
            field=f"recording:{case.case_id}",
        )
    except CredentialLeakError as exc:
        return None, f"credential guard rejected output: {exc}"

    candidate = case.model_copy(
        update={
            "fixture": entry.fixture,
            "reply_fixture": entry.reply_fixture,
        }
    )
    replay_result = run_case(candidate, fixture_planner(candidate))
    if not replay_result.passed:
        reason = "; ".join(replay_result.failures) or "offline round-trip failed"
        return None, f"offline round-trip failed: {reason}"

    return entry, None


def build_recording_from_live(
    eval_set: EvalSet,
    outcomes_by_id: dict[str, LiveOutcome],
    results_by_id: dict[str, CaseResult],
    *,
    model: str,
    dry_run: bool = False,
) -> tuple[EvalRecording, RecordSummary]:
    """Build a verified recording snapshot from a live evaluation run.

    Args:
        eval_set: Loaded evaluation set.
        outcomes_by_id: Captured `LiveOutcome` instances keyed by `case_id`.
        results_by_id: Evaluated `CaseResult` instances keyed by `case_id`.
        model: Model identifier that produced the live outcomes.
        dry_run: Whether the caller intends to preview without writing case files.

    Returns:
        Tuple of `(EvalRecording, RecordSummary)`.
    """
    entries: dict[str, RecordedCaseEntry] = {}
    skipped: list[str] = []
    rejected: dict[str, str] = {}

    for case in eval_set.cases:
        result = results_by_id.get(case.case_id)
        if result is None or result.status == "skipped":
            skipped.append(case.case_id)
            continue
        outcome = outcomes_by_id.get(case.case_id)
        if outcome is None:
            rejected[case.case_id] = "missing captured live outcome"
            continue

        entry, reason = verify_outcome_for_recording(case, outcome, result)
        if entry is None:
            rejected[case.case_id] = reason or "rejected"
        else:
            entries[case.case_id] = entry

    recording = EvalRecording(
        version=eval_set.version,
        model=model,
        recorded_at=datetime.now(UTC).isoformat(),
        entries=entries,
    )
    summary = RecordSummary(
        skipped_case_ids=skipped,
        rejected_cases=rejected,
        dry_run=dry_run,
    )
    return recording, summary


def apply_recording_to_case_files(
    recording: EvalRecording,
    case_paths: Sequence[Path],
    *,
    dry_run: bool = False,
) -> tuple[list[str], list[str]]:
    """Apply verified recording entries to source case JSON files deterministically.

    Args:
        recording: Verified recording snapshot.
        case_paths: Ordered paths to source case JSON files.
        dry_run: When True, compute diffs without modifying files on disk.

    Returns:
        Tuple of `(updated_case_ids, unchanged_case_ids)`.
    """
    updated_ids: list[str] = []
    unchanged_ids: list[str] = []

    for path in case_paths:
        payload = cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))
        raw_cases = payload.get("cases")
        if not isinstance(raw_cases, list):
            continue

        file_changed = False
        for raw_case in cast("list[object]", raw_cases):
            if not isinstance(raw_case, dict):
                continue
            case_dict = cast("dict[str, Any]", raw_case)
            case_id = str(case_dict.get("case_id") or "")
            entry = recording.entries.get(case_id)
            if entry is None:
                continue

            changed = False
            if case_dict.get("fixture") != entry.fixture:
                case_dict["fixture"] = entry.fixture
                changed = True

            has_reply_key = "reply_fixture" in case_dict
            if entry.reply_fixture is not None:
                if case_dict.get("reply_fixture") != entry.reply_fixture:
                    case_dict["reply_fixture"] = entry.reply_fixture
                    changed = True
            elif has_reply_key and case_dict.get("reply_fixture") is not None:
                case_dict["reply_fixture"] = None
                changed = True

            if changed:
                updated_ids.append(case_id)
                file_changed = True
            else:
                unchanged_ids.append(case_id)

        if file_changed and not dry_run:
            serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            check_credentials(serialized, field=str(path))
            path.write_text(serialized, encoding="utf-8")

    return updated_ids, unchanged_ids


def write_recording(recording: EvalRecording, path: Path) -> Path:
    """Persist a verified recording snapshot after credential checking.

    Args:
        recording: Recording snapshot to save.
        path: Output JSON file path.

    Returns:
        Path written to disk.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = (
        json.dumps(recording.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n"
    )
    check_credentials(serialized, field=str(path))
    path.write_text(serialized, encoding="utf-8")
    return path


def load_recording(path: Path) -> EvalRecording:
    """Load and validate a saved recording snapshot from disk.

    Args:
        path: Path to the recording JSON file.

    Returns:
        Validated `EvalRecording`.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    return EvalRecording.model_validate(payload)


def replay_recording(
    eval_set: EvalSet,
    recording: EvalRecording,
) -> list[CaseResult]:
    """Replay a saved recording snapshot offline through the standard evaluator.

    Cases not present in the recording are marked skipped (`not-in-recording`),
    allowing partial snapshots to be replayed cleanly without live calls.

    Args:
        eval_set: Loaded evaluation set defining expectations.
        recording: Saved recording snapshot to replay.

    Returns:
        Per-case evaluation results in set order.
    """
    results: list[CaseResult] = []
    for case in eval_set.cases:
        entry = recording.entries.get(case.case_id)
        if entry is None:
            results.append(skipped_result(case, "not-in-recording"))
            continue
        candidate = case.model_copy(
            update={
                "fixture": entry.fixture,
                "reply_fixture": entry.reply_fixture,
            }
        )
        results.append(run_case(candidate, fixture_planner(candidate)))
    return results
