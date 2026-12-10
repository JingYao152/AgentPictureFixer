"""CLI entry point for the agent behavior evaluation."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING

from tests.eval.report import (
    build_report,
    install_log_redaction,
    render_markdown,
    report_payload,
    write_reports,
)
from tests.eval.runner import load_eval_sets, run_eval_set

if TYPE_CHECKING:
    from tests.eval.live import LiveOutcome

CASES_PATH = Path(__file__).with_name("cases.json")
AGENT_MODES_CASES_PATH = Path(__file__).with_name("cases") / "agent-modes.json"
DEFAULT_ARTIFACTS_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "eval"
DEFAULT_BASELINE_PATH = Path(__file__).with_name("baseline.json")
DEFAULT_RECORDING_PATH = DEFAULT_ARTIFACTS_DIR / "recording-latest.json"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_SKIPPED = 2


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse CLI arguments.

    Args:
        argv: Argument list, or None to read `sys.argv`.

    Returns:
        Parsed arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("offline", "live", "replay"),
        default=os.getenv("EVAL_MODE", "offline"),
        help="Evaluation mode; live calls the model, replay runs a saved snapshot.",
    )
    parser.add_argument(
        "--max-invocations",
        type=int,
        default=None,
        help="Override EVAL_MAX_INVOCATIONS for live runs.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE_PATH,
        help="Baseline file used for regression comparison.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Write the current run's pass states as the new baseline.",
    )
    parser.add_argument(
        "--from-report",
        type=Path,
        default=None,
        help="Write the baseline from a saved live report instead of running.",
    )
    parser.add_argument(
        "--record-fixtures",
        action="store_true",
        help="Record verified passing live outcomes into a snapshot and case files.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview verified fixture updates without writing case files.",
    )
    parser.add_argument(
        "--recording",
        type=Path,
        default=DEFAULT_RECORDING_PATH,
        help="Snapshot JSON path for --record-fixtures and --mode replay.",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=DEFAULT_ARTIFACTS_DIR,
        help="Directory receiving the report files.",
    )
    return parser.parse_args(argv)


def _run_live(args: argparse.Namespace) -> int:
    """Run the live channel and write its report.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code.
    """
    from tests.eval import live as live_module
    from tests.eval.baseline import (
        baseline_from_report,
        load_baseline,
        regressions,
        write_baseline,
    )
    from tests.eval.models import REQUIRED_CATEGORIES
    from tests.eval.record import (
        apply_recording_to_case_files,
        build_recording_from_live,
        write_recording,
    )
    from tests.eval.runner import run_live_eval_set

    live_module.clear_model_caches()
    baseline_target = args.baseline

    if args.from_report is not None:
        baseline = baseline_from_report(
            json.loads(args.from_report.read_text(encoding="utf-8"))
        )
        write_baseline(baseline, baseline_target)
        print(f"baseline written to {baseline_target} from {args.from_report}")
        return EXIT_OK

    max_invocations = (
        args.max_invocations
        if args.max_invocations is not None
        else live_module.max_invocations_from_env()
    )
    counter = live_module.InvocationCounter(max_invocations)
    install_log_redaction()

    models = None
    try:
        from app.agent.planner import get_planner

        models = get_planner()
    except Exception:
        models = None
    if models is None:
        print("live evaluation skipped: no planning model is configured")
        return EXIT_SKIPPED

    plan_model = live_module.build_live_plan_model(counter)
    clarify_model = live_module.build_live_clarify_model(counter)
    ok, reason = live_module.probe_endpoint(counter, clarify_model)
    if not ok:
        print(f"live evaluation skipped: {reason}")
        return EXIT_SKIPPED

    case_paths = [CASES_PATH, AGENT_MODES_CASES_PATH]
    eval_set = load_eval_sets(case_paths)
    model_name = _model_name()
    captured_outcomes: dict[str, LiveOutcome] = {}

    try:
        results = run_live_eval_set(
            eval_set,
            counter,
            plan_model=plan_model,
            clarify_model=clarify_model,
            outcomes_out=captured_outcomes if args.record_fixtures else None,
        )
    except live_module.BudgetExceeded as exc:
        print(f"live evaluation aborted: {exc}")
        return EXIT_FAILED

    baseline = load_baseline(baseline_target)
    regressed: list[object] = []
    baseline_state = "none"
    model_mismatch = bool(baseline and baseline.model and baseline.model != model_name)
    if baseline is not None:
        baseline_state = "mismatch" if model_mismatch else "compared"
        if not model_mismatch and not args.update_baseline:
            regressed = list(
                regressions(results, baseline, required_categories=REQUIRED_CATEGORIES)
            )

    report = build_report(
        eval_set.version,
        results,
        mode="live",
        model=model_name,
        baseline=baseline_state,
    )
    write_reports(report, args.report_dir, prefix="live-latest")
    print(render_markdown(report), end="")

    if args.record_fixtures:
        results_by_id = {result.case_id: result for result in results}
        recording, summary = build_recording_from_live(
            eval_set,
            captured_outcomes,
            results_by_id,
            model=model_name,
            dry_run=args.dry_run,
        )
        write_recording(recording, args.recording)
        updated, unchanged = apply_recording_to_case_files(
            recording, case_paths, dry_run=args.dry_run
        )
        summary.updated_case_ids = updated
        summary.unchanged_case_ids = unchanged
        mode_label = "dry-run" if args.dry_run else "applied"
        print(
            f"record ({mode_label}): {len(updated)} updated, "
            f"{len(unchanged)} unchanged, {len(summary.rejected_cases)} rejected, "
            f"{len(summary.skipped_case_ids)} skipped; snapshot={args.recording}"
        )

    if args.update_baseline:
        write_baseline(baseline_from_report(report_payload(report)), baseline_target)
        print(f"baseline written to {baseline_target}")
        return EXIT_OK

    if model_mismatch:
        print(
            "live evaluation failed: baseline model "
            f"{baseline.model!r} differs from current model {model_name!r}"  # type: ignore[union-attr]
        )
        return EXIT_FAILED
    if baseline is None:
        print("baseline: none (record one with --from-report)")
        return EXIT_OK
    if regressed:
        print("regressions against baseline:")
        for result in regressed:
            print(f"- {result.case_id}: {', '.join(result.failures)}")  # type: ignore[attr-defined]
        return EXIT_FAILED
    print("baseline: compared (no regressions)")
    return EXIT_OK


def _run_replay(args: argparse.Namespace) -> int:
    """Replay a saved recording snapshot offline and write reports.

    Args:
        args: Parsed arguments.

    Returns:
        Exit code 0 on success, 1 on failure, 2 if recording file is missing.
    """
    from tests.eval.record import load_recording, replay_recording

    recording_path: Path = args.recording
    if not recording_path.exists():
        print(f"replay evaluation skipped: recording not found at {recording_path}")
        return EXIT_SKIPPED

    eval_set = load_eval_sets([CASES_PATH, AGENT_MODES_CASES_PATH])
    recording = load_recording(recording_path)
    results = replay_recording(eval_set, recording)
    report = build_report(
        eval_set.version,
        results,
        mode="replay",
        model=recording.model,
    )
    write_reports(report, args.report_dir, prefix="replay-latest")
    print(render_markdown(report), end="")
    return EXIT_FAILED if report.failed > 0 else EXIT_OK


def _model_name() -> str:
    """Return the configured planning model name.

    Returns:
        Model identifier, or an empty string when planning is disabled.
    """
    from app.core.config import settings

    return settings.planner_model or ""


def _run_offline(args: argparse.Namespace) -> int:
    """Run the offline evaluation and write its report.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code.
    """
    eval_set = load_eval_sets([CASES_PATH, AGENT_MODES_CASES_PATH])
    results = run_eval_set(eval_set)
    report = build_report(eval_set.version, results)
    write_reports(report, args.report_dir)
    print(render_markdown(report), end="")
    return EXIT_FAILED if report.failed > 0 else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the evaluation suite, write reports, and print the summary.

    Args:
        argv: Optional argument list for tests.

    Returns:
        Exit code 0 on success, 1 on failure, 2 when skipped.
    """
    args = _parse_args(argv)
    if args.mode == "live":
        return _run_live(args)
    if args.mode == "replay":
        return _run_replay(args)
    from tests.eval.live import clear_model_caches

    clear_model_caches()
    return _run_offline(args)


if __name__ == "__main__":
    sys.exit(main())
