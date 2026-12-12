"""CLI entry point for the HackerRank Orchestrate December 2026 campaign agent.

Usage:
    python code/main.py                              # Run all 500 scored requests -> output.csv
    python code/main.py --sample                     # Run all 37 sample requests -> code/sample_predictions.csv
    python code/main.py --sample --cases case_01,case_32,case_12
    python code/main.py --sample --limit 5 --workers 3
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

# Ensure code/ is importable whether invoked from repo root or inside code/
CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.orchestrator import CampaignOrchestrator
from agent.schemas import CampaignPlan
from agent.trace_logger import TraceLogger
from agent.usage_tracker import UsageTracker
from config import (
    EVAL_DIR,
    MAX_WORKERS,
    OUTPUT_CSV_COLUMNS,
    OUTPUT_CSV_PATH,
    REASONING_MODEL,
    SAMPLE_OUTPUT_CSV_PATH,
    SAMPLE_TRACES_DIR,
    TRACES_DIR,
    USAGE_REPORT_PATH,
)
from tools.data_store import DataStore, load_requests


def write_output_csv(plans: list[CampaignPlan], output_path: Path) -> None:
    """Write CampaignPlans to CSV with UTF-8 encoding, LF line endings, and exact header."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".csv.tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=OUTPUT_CSV_COLUMNS,
            lineterminator="\n",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        for plan in plans:
            writer.writerow(plan.to_csv_row())
    tmp_path.replace(output_path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the HackerRank Orchestrate Dec 2026 campaign planning agent."
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Run on dataset/sample_marketing_requests.csv instead of dataset/marketing_requests.csv.",
    )
    parser.add_argument(
        "--cases",
        type=str,
        default="",
        help="Comma-separated list of specific case_ids to run (e.g. case_01,case_32,case_12).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of requests to run (after optional --cases filter).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=MAX_WORKERS,
        help=f"Number of concurrent worker threads (default: {MAX_WORKERS}).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=REASONING_MODEL,
        help=f"Reasoning model name (OpenAI or Gemini; default: {REASONING_MODEL}).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore cached per-case checkpoints and rerun selected cases.",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="",
        help="Optional explicit path for output CSV.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    t0 = time.monotonic()

    requests = load_requests(sample=args.sample)

    if args.cases:
        wanted = [c.strip() for c in args.cases.split(",") if c.strip()]
        wanted_set = set(wanted)
        requests = [r for r in requests if r.case_id in wanted_set]
        missing = wanted_set - {r.case_id for r in requests}
        if missing:
            print(f"ERROR: Unknown case_id(s): {sorted(missing)}", file=sys.stderr)
            return 1

    if args.limit is not None:
        requests = requests[: args.limit]

    if not requests:
        print("ERROR: No requests matched the given filters.", file=sys.stderr)
        return 1

    is_subset = bool(args.cases or args.limit is not None)

    if args.sample:
        traces_dir = SAMPLE_TRACES_DIR
        usage_log_path = SAMPLE_TRACES_DIR / "usage_log.jsonl"
        usage_report_path = EVAL_DIR / "sample_usage_report.md"
        default_csv_path = SAMPLE_OUTPUT_CSV_PATH
        run_label = f"Sample Run ({len(requests)} requests)"
    else:
        traces_dir = TRACES_DIR
        usage_log_path = TRACES_DIR / "usage_log.jsonl"
        usage_report_path = (
            EVAL_DIR / "subset_usage_report.md" if is_subset else USAGE_REPORT_PATH
        )
        default_csv_path = (
            CODE_DIR / "subset_predictions.csv" if is_subset else OUTPUT_CSV_PATH
        )
        run_label = (
            f"Scored Subset Run ({len(requests)} requests)"
            if is_subset
            else f"Full Scored Run ({len(requests)} requests)"
        )

    output_csv_path = Path(args.output) if args.output else default_csv_path

    print(
        f"Starting {run_label} | model={args.model} | workers={args.workers} | "
        f"output={output_csv_path}",
        flush=True,
    )

    data_store = DataStore()
    trace_logger = TraceLogger(traces_dir=traces_dir)
    usage_tracker = UsageTracker(log_path=usage_log_path)

    try:
        orchestrator = CampaignOrchestrator(
            data_store=data_store,
            usage_tracker=usage_tracker,
            trace_logger=trace_logger,
            model=args.model,
        )
        results = orchestrator.run_batch(
            requests,
            max_workers=args.workers,
            force_rerun=args.force,
        )
    finally:
        data_store.close()

    plans = [plan for _, plan, _, _ in results]
    write_output_csv(plans, output_csv_path)
    usage_tracker.write_markdown_report(
        num_requests=len(requests),
        output_path=usage_report_path,
        run_label=run_label,
    )

    elapsed = time.monotonic() - t0
    stats = usage_tracker.summary(num_requests=len(requests))
    failed_cases = [req.case_id for req, _, ver, _ in results if not ver.passed]

    print(
        f"\nSaved {len(plans)} row(s) to {output_csv_path}\n"
        f"Saved usage report to {usage_report_path}\n"
        f"Elapsed: {elapsed:.1f}s | Total calls: {stats['total_calls']} | "
        f"Total tokens: {stats['total_tokens']:,} | "
        f"Est. cost: ${stats['estimated_total_cost_usd']:.4f}",
        flush=True,
    )
    if failed_cases:
        print(f"WARNING: Verifier failures in {len(failed_cases)} case(s): {failed_cases}", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
