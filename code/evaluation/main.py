"""Evaluator CLI: audits all cases across Evidence, Reasoning, and Decision -> evaluation.md.

Usage:
    python code/evaluation/main.py            # Evaluate full 500-case output.csv -> code/evaluation/evaluation.md
    python code/evaluation/main.py --sample   # Evaluate 37-case sample run -> code/evaluation/sample_evaluation.md
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure code/ is importable whether invoked from repo root or inside code/evaluation/
CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.schemas import CampaignPlan
from agent.trace_logger import TraceLogger
from config import (
    DATASET_DIR,
    EVAL_DIR,
    EVALUATION_REPORT_PATH,
    OUTPUT_CSV_COLUMNS,
    OUTPUT_CSV_PATH,
    SAMPLE_OUTPUT_CSV_PATH,
    SAMPLE_TRACES_DIR,
    TRACES_DIR,
)
from evaluation.checks import CaseEvaluation, compare_with_sample_truth, evaluate_case
from tools.data_store import DataStore, load_requests
from tools.metrics_engine import build_evidence_dossier


def _load_csv_rows(path: Path) -> tuple[list[str], dict[str, dict[str, str]]]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        rows = {r["case_id"]: r for r in reader}
    return header, rows


def _row_to_plan(row: dict[str, str]) -> CampaignPlan:
    return CampaignPlan(
        case_id=row["case_id"],
        allocations=json.loads(row["allocations_json"]),
        unallocated_budget_usd=float(row["unallocated_budget_usd"]),
        decision_metrics=json.loads(row["decision_metrics_json"]),
        creative_recommendations=json.loads(row["creative_recommendations_json"]),
        comparisons=json.loads(row["comparisons_json"]),
        evidence_refs=json.loads(row["evidence_refs_json"]),
        rationale=row["rationale"],
    )


def render_evaluation_markdown(
    evals: list[CaseEvaluation],
    *,
    run_label: str,
    csv_path: Path,
    header_ok: bool,
    row_count_ok: bool,
    missing_case_ids: list[str],
    gt_comparison: dict[str, Any] | None = None,
) -> str:
    n = len(evals)
    n_pass = sum(1 for e in evals if e.verdict == "PASS")
    n_warn = sum(1 for e in evals if e.verdict == "WARN")
    n_fail = sum(1 for e in evals if e.verdict == "FAIL")

    ev_pass = sum(1 for e in evals if e.evidence.status == "PASS")
    rs_pass = sum(1 for e in evals if e.reasoning.status == "PASS")
    dc_pass = sum(1 for e in evals if e.decision.status == "PASS")
    retries = sum(max(0, e.attempts_used - 1) for e in evals)

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# Campaign Agent Evaluation Report",
        "",
        f"- **Run:** {run_label}",
        f"- **Generated (UTC):** {generated_at}",
        f"- **Evaluated CSV:** `{csv_path.name}`",
        f"- **CSV Header Valid:** `{header_ok}` | **Exact Case Coverage:** `{row_count_ok}` (missing: {len(missing_case_ids)})",
        f"- **Total Cases Evaluated:** {n}",
        f"- **Overall Verdicts:** **PASS:** {n_pass} | **WARN:** {n_warn} | **FAIL:** {n_fail}",
        f"- **Pillar PASS Counts:** Evidence={ev_pass}/{n}, Reasoning={rs_pass}/{n}, Decision={dc_pass}/{n}",
        f"- **Total Verifier Self-Correction Retries Used:** {retries}",
        "",
    ]

    if gt_comparison is not None:
        tc = gt_comparison["total_compared"]
        cr_n = max(gt_comparison["cr_truth_nonempty"], 1)
        tf_n = max(gt_comparison["test_fields_total"], 1)
        lines.extend(
            [
                "## Ground-Truth Benchmark vs. `dataset/sample_output.csv`",
                "",
                "| Metric | Matched | Rate |",
                "| --- | ---: | ---: |",
                f"| Exact Allocations (`ad_id`, `scope_id`, `allocation_usd`) | {gt_comparison['alloc_exact']}/{tc} | {100.0 * gt_comparison['alloc_exact'] / max(tc, 1):.1f}% |",
                f"| Exact Unallocated Budget (`unallocated_budget_usd`) | {gt_comparison['unalloc_exact']}/{tc} | {100.0 * gt_comparison['unalloc_exact'] / max(tc, 1):.1f}% |",
                f"| Exact Decision-Metric Pairs (`pred == truth`) | {gt_comparison['dm_pair_exact']}/{tc} | {100.0 * gt_comparison['dm_pair_exact'] / max(tc, 1):.1f}% |",
                f"| Citation Recall (micro: `{gt_comparison['total_recalled_refs']}/{gt_comparison['total_truth_refs']}`) | {gt_comparison['total_recalled_refs']}/{gt_comparison['total_truth_refs']} | {gt_comparison['citation_recall_micro_pct']:.1f}% (mean {gt_comparison['citation_recall_mean_pct']:.1f}%) |",
                f"| Creative Recommendations Presence Match | {gt_comparison['cr_presence_match']}/{tc} | {100.0 * gt_comparison['cr_presence_match'] / max(tc, 1):.1f}% |",
                f"| Creative Recommendation `ad_variant_id` Match | {gt_comparison['cr_ad_id_match']}/{gt_comparison['cr_truth_nonempty']} | {100.0 * gt_comparison['cr_ad_id_match'] / cr_n:.1f}% |",
                f"| Comparisons Status Alignment (`analyzed`/`proposed`) | {gt_comparison['comp_status_match']}/{tc} | {100.0 * gt_comparison['comp_status_match'] / max(tc, 1):.1f}% |",
                f"| Proposed Test Feasibility Fields (`cost`/`avail`/`fits_budget`) | {gt_comparison['test_fields_match']}/{gt_comparison['test_fields_total']} | {100.0 * gt_comparison['test_fields_match'] / tf_n:.1f}% |",
                "",
            ]
        )
        if gt_comparison["discrepancies"]:
            lines.extend(["### Sample Discrepancies vs. Worked Ground Truth", ""])
            for d in gt_comparison["discrepancies"]:
                lines.append(f"- **`{d['case_id']}`:** " + " | ".join(d["diffs"]))
            lines.append("")

    # Highlight any WARN or FAIL cases up front for quick triage
    flagged = [e for e in evals if e.verdict != "PASS"]
    if flagged:
        lines.extend(["## Flagged Cases (WARN / FAIL)", ""])
        for e in flagged:
            lines.append(
                f"- **`{e.case_id}` ({e.verdict})** "
                f"[Evidence={e.evidence.status}, Reasoning={e.reasoning.status}, Decision={e.decision.status}]: "
                f"{e.reason_summary()}"
            )
        lines.append("")

    # Full per-case verdict table (one verdict per case_id, as required by problem_statement.md)
    lines.extend(
        [
            "## Per-Case Verdicts",
            "",
            "| `case_id` | Campaign | Verdict | Evidence | Reasoning | Decision | Steps | Reason |",
            "| --- | --- | :---: | :---: | :---: | :---: | --- | --- |",
        ]
    )
    for e in evals:
        reason_cell = e.reason_summary().replace("|", "\\|").replace("\n", " ")
        steps_cell = e.trace_steps_summary.replace("|", "\\|")
        lines.append(
            f"| `{e.case_id}` | `{e.campaign_id}` | **{e.verdict}** | "
            f"{e.evidence.status} | {e.reasoning.status} | {e.decision.status} | "
            f"`{steps_cell}` | {reason_cell} |"
        )
    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate campaign agent outputs and traces.")
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Evaluate sample run (code/sample_predictions.csv + code/traces_sample/) and compare to dataset/sample_output.csv.",
    )
    parser.add_argument(
        "--csv",
        type=str,
        default="",
        help="Optional explicit CSV path to evaluate.",
    )
    parser.add_argument(
        "--traces-dir",
        type=str,
        default="",
        help="Optional explicit traces directory.",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="",
        help="Optional explicit output Markdown report path.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    requests = load_requests(sample=args.sample)

    if args.sample:
        csv_path = Path(args.csv) if args.csv else SAMPLE_OUTPUT_CSV_PATH
        traces_dir = Path(args.traces_dir) if args.traces_dir else SAMPLE_TRACES_DIR
        report_path = (
            Path(args.output) if args.output else (EVAL_DIR / "sample_evaluation.md")
        )
        run_label = f"Sample Run ({len(requests)} requests)"
    else:
        csv_path = Path(args.csv) if args.csv else OUTPUT_CSV_PATH
        traces_dir = Path(args.traces_dir) if args.traces_dir else TRACES_DIR
        report_path = Path(args.output) if args.output else EVALUATION_REPORT_PATH
        run_label = f"Full Scored Run ({len(requests)} requests)"

    if not csv_path.exists():
        print(f"ERROR: CSV not found at {csv_path}", file=sys.stderr)
        return 1

    header, pred_rows = _load_csv_rows(csv_path)
    header_ok = header == OUTPUT_CSV_COLUMNS
    expected_ids = [r.case_id for r in requests]
    missing_ids = [cid for cid in expected_ids if cid not in pred_rows]
    row_count_ok = (len(pred_rows) == len(requests)) and (len(missing_ids) == 0)

    data_store = DataStore()
    trace_logger = TraceLogger(traces_dir=traces_dir)
    evals: list[CaseEvaluation] = []

    try:
        for req in requests:
            raw_bundle = data_store.build_raw_case_bundle(req)
            dossier = build_evidence_dossier(req, raw_bundle)
            trace = trace_logger.load_trace(req.case_id)
            row = pred_rows.get(req.case_id)
            if row is None:
                from evaluation.checks import PillarResult

                evals.append(
                    CaseEvaluation(
                        case_id=req.case_id,
                        campaign_id=req.campaign_id,
                        verdict="FAIL",
                        evidence=PillarResult("Evidence", "FAIL", ["Missing row in output CSV."]),
                        reasoning=PillarResult("Reasoning", "FAIL", ["Missing row in output CSV."]),
                        decision=PillarResult("Decision", "FAIL", ["Missing row in output CSV."]),
                        attempts_used=0,
                        media_assets_count=0,
                        trace_steps_summary="missing",
                    )
                )
                continue
            try:
                plan = _row_to_plan(row)
                evals.append(evaluate_case(plan, req, dossier, trace))
            except Exception as exc:
                from evaluation.checks import PillarResult

                evals.append(
                    CaseEvaluation(
                        case_id=req.case_id,
                        campaign_id=req.campaign_id,
                        verdict="FAIL",
                        evidence=PillarResult("Evidence", "FAIL", [f"Row parse error: {exc}"]),
                        reasoning=PillarResult("Reasoning", "FAIL", [f"Row parse error: {exc}"]),
                        decision=PillarResult("Decision", "FAIL", [f"Row parse error: {exc}"]),
                        attempts_used=0,
                        media_assets_count=0,
                        trace_steps_summary="parse_error",
                    )
                )
    finally:
        data_store.close()

    gt_comparison = None
    if args.sample:
        _, truth_rows = _load_csv_rows(DATASET_DIR / "sample_output.csv")
        gt_comparison = compare_with_sample_truth(pred_rows, truth_rows)

    md = render_evaluation_markdown(
        evals,
        run_label=run_label,
        csv_path=csv_path,
        header_ok=header_ok,
        row_count_ok=row_count_ok,
        missing_case_ids=missing_ids,
        gt_comparison=gt_comparison,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)

    n_pass = sum(1 for e in evals if e.verdict == "PASS")
    n_warn = sum(1 for e in evals if e.verdict == "WARN")
    n_fail = sum(1 for e in evals if e.verdict == "FAIL")
    print(
        f"Evaluation complete -> {report_path}\n"
        f"Verdicts: PASS={n_pass}, WARN={n_warn}, FAIL={n_fail} (total={len(evals)})"
    )
    if gt_comparison is not None:
        tc = gt_comparison["total_compared"]
        print(
            f"Ground-truth match (n={tc}): "
            f"alloc_exact={gt_comparison['alloc_exact']}/{tc}, "
            f"unalloc_exact={gt_comparison['unalloc_exact']}/{tc}, "
            f"dm_exact={gt_comparison['dm_pair_exact']}/{tc}, "
            f"citation_recall={gt_comparison['citation_recall_micro_pct']:.1f}% "
            f"(mean {gt_comparison['citation_recall_mean_pct']:.1f}%), "
            f"cr_presence={gt_comparison['cr_presence_match']}/{tc}, "
            f"cr_ad_id={gt_comparison['cr_ad_id_match']}/{gt_comparison['cr_truth_nonempty']}, "
            f"comp_status={gt_comparison['comp_status_match']}/{tc}, "
            f"test_fields={gt_comparison['test_fields_match']}/{gt_comparison['test_fields_total']}"
        )
    return 0 if n_fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
