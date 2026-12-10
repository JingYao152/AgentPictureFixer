"""Unit tests for verified eval fixture recording and offline replay."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from tests.eval.__main__ import EXIT_OK, EXIT_SKIPPED, main
from tests.eval.live import LiveOutcome
from tests.eval.models import EvalCase, EvalSet, ExpectedBehavior, ParamConstraint
from tests.eval.record import (
    apply_recording_to_case_files,
    build_recording_from_live,
    load_recording,
    replay_recording,
    verify_outcome_for_recording,
    write_recording,
)
from tests.eval.runner import CaseResult, fixture_planner, run_case, skipped_result

if TYPE_CHECKING:
    from pathlib import Path


def _plan_case(case_id: str = "single-flip") -> EvalCase:
    return EvalCase(
        case_id=case_id,
        category="single_action",
        instruction="水平翻转一下",
        fixture=[{"tool": "flip_horizontal", "params": {}}],
        expected=ExpectedBehavior(
            mode="plan",
            tools=["flip_horizontal"],
            ordered=True,
            require_confirmation=False,
            terminal_status="completed",
        ),
    )


def _reply_case(case_id: str = "reply-advice") -> EvalCase:
    return EvalCase(
        case_id=case_id,
        category="conversational_reply",
        instruction="这张图怎么调更好看?",
        fixture=None,
        reply_fixture="原始建议文案",
        expected=ExpectedBehavior(mode="reply", tools=[]),
    )


def _eval_set_for_replay() -> EvalSet:
    return EvalSet(
        version="1",
        cases=[
            _plan_case("single-flip"),
            EvalCase(
                case_id="multi-step-1",
                category="multi_step",
                instruction="去背景再调亮",
                fixture=[
                    {"tool": "remove_background", "params": {}},
                    {
                        "tool": "adjust_color",
                        "params": {"layer_id": "active_layer", "exposure": 0.2},
                    },
                ],
                expected=ExpectedBehavior(
                    mode="plan",
                    tools=["remove_background", "adjust_color"],
                    require_confirmation=True,
                    param_constraints=[
                        ParamConstraint(
                            step="step_2", field="exposure", op="gt", value=0
                        )
                    ],
                ),
            ),
            EvalCase(
                case_id="ambig-1",
                category="ambiguous_target",
                instruction="调亮一点",
                fixture=[
                    {
                        "tool": "adjust_color",
                        "params": {"layer_id": "active_layer", "exposure": 0.2},
                    }
                ],
                expected=ExpectedBehavior(mode="plan", tools=["adjust_color"]),
            ),
            EvalCase(
                case_id="unsup-1",
                category="unsupported",
                instruction="写一首诗",
                fixture=None,
                expected=ExpectedBehavior(
                    mode="unsupported",
                    tools=[],
                    terminal_status="failed",
                    error="instruction_unrecognized",
                ),
            ),
            EvalCase(
                case_id="confirm-1",
                category="needs_confirmation",
                instruction="放大两倍",
                fixture=[
                    {
                        "tool": "upscale",
                        "params": {"layer_id": "active_layer", "scale": 2.0},
                    }
                ],
                expected=ExpectedBehavior(mode="plan", tools=["upscale"]),
            ),
            EvalCase(
                case_id="retry-1",
                category="failure_retry",
                instruction="放大四倍",
                fixture=[
                    {
                        "tool": "upscale",
                        "params": {"layer_id": "active_layer", "scale": 4.0},
                    }
                ],
                expected=ExpectedBehavior(
                    mode="plan",
                    tools=["upscale"],
                    terminal_status="failed",
                    fail_step="step_1",
                ),
            ),
            _reply_case("reply-advice"),
        ],
    )


def test_verify_promotes_passing_plan_and_reply() -> None:
    """Passing plan and reply outcomes pass round-trip verification."""
    plan_case = _plan_case()
    plan_outcome = LiveOutcome(
        mode="plan", steps=[{"tool": "flip_horizontal", "params": {}}]
    )
    plan_result = run_case(plan_case, fixture_planner(plan_case), live=plan_outcome)
    entry, reason = verify_outcome_for_recording(plan_case, plan_outcome, plan_result)
    assert reason is None
    assert entry is not None
    assert entry.fixture == [{"tool": "flip_horizontal", "params": {}}]

    reply_case = _reply_case()
    reply_outcome = LiveOutcome(mode="reply", reply_text="建议提高曝光 +0.15。")
    reply_result = run_case(reply_case, fixture_planner(reply_case), live=reply_outcome)
    reply_entry, reply_reason = verify_outcome_for_recording(
        reply_case, reply_outcome, reply_result
    )
    assert reply_reason is None
    assert reply_entry is not None
    assert reply_entry.reply_fixture == "建议提高曝光 +0.15。"


def test_verify_rejects_failed_fallback_and_secret_outcomes() -> None:
    """Failing, fallback, skipped, and secret-bearing outcomes are rejected."""
    plan_case = _plan_case()
    bad_outcome = LiveOutcome(
        mode="plan", steps=[{"tool": "rotate_layer", "params": {}}]
    )
    bad_result = run_case(plan_case, fixture_planner(plan_case), live=bad_outcome)
    entry, reason = verify_outcome_for_recording(plan_case, bad_outcome, bad_result)
    assert entry is None
    assert reason is not None and "live failed" in reason

    skipped = skipped_result(plan_case, "offline-guardrail")
    entry_skip, reason_skip = verify_outcome_for_recording(
        plan_case, bad_outcome, skipped
    )
    assert entry_skip is None
    assert reason_skip is not None and "skipped" in reason_skip

    reply_case = _reply_case()
    secret_outcome = LiveOutcome(
        mode="reply", reply_text="Use key sk-live-secret12345 to proceed"
    )
    secret_result = CaseResult(
        case_id=reply_case.case_id,
        category=reply_case.category,
        passed=True,
        failures=(),
        expected_tools=(),
        actual_tools=(),
    )
    entry_secret, reason_secret = verify_outcome_for_recording(
        reply_case, secret_outcome, secret_result
    )
    assert entry_secret is None
    assert reason_secret is not None and "credential" in reason_secret

    fallback_outcome = LiveOutcome(
        mode="clarify", reply_text="fallback", used_fallback=True
    )
    entry_fb, reason_fb = verify_outcome_for_recording(
        reply_case, fallback_outcome, secret_result
    )
    assert entry_fb is None
    assert reason_fb is not None and "fallback" in reason_fb


def test_apply_recording_dry_run_and_disk_update(tmp_path: Path) -> None:
    """Dry-run previews without editing; non-dry-run writes deterministically."""
    case_file = tmp_path / "cases.json"
    eval_set = _eval_set_for_replay()
    original_payload = eval_set.model_dump(mode="json")
    original_text = json.dumps(original_payload, ensure_ascii=False, indent=2) + "\n"
    case_file.write_text(original_text, encoding="utf-8")

    reply_case = eval_set.cases[-1]
    new_outcome = LiveOutcome(mode="reply", reply_text="新的实测建议回复。")
    live_res = run_case(reply_case, fixture_planner(reply_case), live=new_outcome)

    recording, summary = build_recording_from_live(
        eval_set,
        {reply_case.case_id: new_outcome},
        {reply_case.case_id: live_res},
        model="test-model",
        dry_run=True,
    )
    assert reply_case.case_id in recording.entries
    assert len(summary.skipped_case_ids) == len(eval_set.cases) - 1

    updated_dry, unchanged_dry = apply_recording_to_case_files(
        recording, [case_file], dry_run=True
    )
    assert updated_dry == [reply_case.case_id]
    assert unchanged_dry == []
    assert case_file.read_text(encoding="utf-8") == original_text

    updated_real, _ = apply_recording_to_case_files(
        recording, [case_file], dry_run=False
    )
    assert updated_real == [reply_case.case_id]
    saved = json.loads(case_file.read_text(encoding="utf-8"))
    assert saved["cases"][-1]["reply_fixture"] == "新的实测建议回复。"


def test_recording_snapshot_and_offline_replay_roundtrip(tmp_path: Path) -> None:
    """Saved recording snapshots replay cleanly offline and via CLI."""
    eval_set = _eval_set_for_replay()
    plan_case = eval_set.cases[0]
    outcome = LiveOutcome(
        mode="plan", steps=[{"tool": "flip_horizontal", "params": {}}]
    )
    live_res = run_case(plan_case, fixture_planner(plan_case), live=outcome)
    recording, _ = build_recording_from_live(
        eval_set,
        {plan_case.case_id: outcome},
        {plan_case.case_id: live_res},
        model="gpt-test",
    )

    snapshot_path = tmp_path / "recording.json"
    write_recording(recording, snapshot_path)
    loaded = load_recording(snapshot_path)
    assert loaded.model == "gpt-test"

    replay_results = replay_recording(eval_set, loaded)
    assert replay_results[0].passed is True
    assert all(r.status == "skipped" for r in replay_results[1:])

    # Missing recording returns EXIT_SKIPPED
    missing_code = main(
        [
            "--mode",
            "replay",
            "--recording",
            str(tmp_path / "missing.json"),
            "--report-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert missing_code == EXIT_SKIPPED

    # Existing recording replays cleanly via CLI
    ok_code = main(
        [
            "--mode",
            "replay",
            "--recording",
            str(snapshot_path),
            "--report-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert ok_code == EXIT_OK
    assert (tmp_path / "reports" / "replay-latest.json").exists()
    assert (tmp_path / "reports" / "replay-latest.md").exists()
