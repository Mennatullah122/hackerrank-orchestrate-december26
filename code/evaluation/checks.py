"""Three-pillar evaluator checks (Evidence, Reasoning, Decision) + sample ground-truth comparator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from agent.schemas import CampaignPlan
from tools.data_store import MarketingRequest
from tools.media_inspector import decide_media_inspection
from tools.verifier import verify_plan

_TEST_PRICE_RX = re.compile(
    r"(\$\d+(?:\.\d+)?[^.]{0,35}\b(per[- ]arm|each arm|for each arm|arm|fee|experiment)\b|\b(per[- ]arm|setup fee|one-time fee|production fee)\b)",
    re.I,
)
_TEST_PROPOSE_RX = re.compile(
    r"\b(propose|draft|sketch|design|specify)\b.{0,50}\b(test|experiment|follow-up|a/b)\b",
    re.I,
)
_TIMESTAMP_RX = re.compile(r"\d{1,2}:\d{2}")


@dataclass
class PillarResult:
    name: str
    status: str  # PASS | WARN | FAIL
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class CaseEvaluation:
    case_id: str
    campaign_id: str
    verdict: str  # PASS | WARN | FAIL
    evidence: PillarResult
    reasoning: PillarResult
    decision: PillarResult
    attempts_used: int
    media_assets_count: int
    trace_steps_summary: str

    def reason_summary(self) -> str:
        all_errs = self.evidence.errors + self.reasoning.errors + self.decision.errors
        all_warns = self.evidence.warnings + self.reasoning.warnings + self.decision.warnings
        if all_errs:
            return "FAIL: " + "; ".join(all_errs[:4])
        if all_warns:
            return "WARN: " + "; ".join(all_warns[:4])
        return (
            f"All checks passed (Evidence/Reasoning/Decision); "
            f"attempts={self.attempts_used}, media_checked={self.media_assets_count}."
        )


def _pillar_status(errors: list[str], warnings: list[str]) -> str:
    if errors:
        return "FAIL"
    if warnings:
        return "WARN"
    return "PASS"


def evaluate_evidence(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
    trace: Optional[dict[str, Any]],
) -> PillarResult:
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if trace is None:
        errors.append("Missing agent trace file for this case.")
    else:
        ev_sum = trace.get("evidence_summary", {})
        if ev_sum.get("as_of") != request.as_of:
            errors.append(
                f"Trace as_of '{ev_sum.get('as_of')}' != request as_of '{request.as_of}'."
            )
        if ev_sum.get("campaign_id") != request.campaign_id:
            errors.append(
                f"Trace campaign_id '{ev_sum.get('campaign_id')}' != '{request.campaign_id}'."
            )
        if not ev_sum.get("brief_file"):
            warnings.append("Campaign brief filename missing in trace evidence summary.")
        notes.append(
            f"brief={ev_sum.get('brief_file')}, scopes={ev_sum.get('num_case_scopes')}, "
            f"delivs={ev_sum.get('num_client_deliveries')}, ab_tests={ev_sum.get('num_ab_tests')}"
        )

    valid_ids = set(dossier["valid_source_ids"])
    if not plan.evidence_refs:
        errors.append("evidence_refs_json is empty.")
    else:
        bad_ids = [r.source_id for r in plan.evidence_refs if r.source_id not in valid_ids]
        if bad_ids:
            errors.append(f"Invalid/post-cutoff source_id(s): {bad_ids[:5]}.")

    # Relevance-gated media inspection check:
    # Pure tabular cases pass cleanly without VLM calls; cases with visual/creative cues
    # should record media inspection if referenced ads have media assets.
    if trace is not None:
        should_inspect, target_ads, gating_reason = decide_media_inspection(
            request.question, dossier
        )
        has_target_media = any(
            (a.get("media_path") or "").strip()
            for a in dossier.get("ads_catalog", [])
            if a["ad_id"] in target_ads
        )
        if should_inspect and has_target_media and not trace.get("media_inspected"):
            warnings.append(
                f"Visual/creative cues detected ({gating_reason}), but trace recorded no media inspection."
            )
        notes.append(f"media_policy={gating_reason}")

    return PillarResult(
        name="Evidence",
        status=_pillar_status(errors, warnings),
        errors=errors,
        warnings=warnings,
        notes=notes,
    )


def evaluate_reasoning(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
) -> PillarResult:
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    # Index computed client metrics by (ad_id, scope_id)
    computed_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for d in dossier["client_deliveries"]:
        computed_by_pair[(d["ad_id"], d["scope_id"])] = d
    for p in dossier.get("pooled_multi_delivery_pairs", []):
        computed_by_pair[(p["ad_id"], p["scope_id"])] = p

    # 1. Cross-check decision_metrics_json against dossier calculations
    for dm in plan.decision_metrics:
        key = (dm.ad_variant_id, dm.scope.scope_id)
        comp = computed_by_pair.get(key)
        if comp is None:
            warnings.append(
                f"decision_metrics entry {key} has no direct client delivery in dossier."
            )
            continue

        cp = comp["primary_metric"]
        cs = comp["secondary_metric"]

        # Primary status & value check (allow LLM calculation when net_value had null CSV unit value)
        is_hidden_net_val = (
            request.objective == "net_value" and request.outcome_value_usd is None
        )
        if not is_hidden_net_val and dm.primary.status != "projected":
            if cp["status"] != dm.primary.status:
                errors.append(
                    f"Metric primary status mismatch for {key}: "
                    f"got '{dm.primary.status}', expected '{cp['status']}'."
                )
            elif cp["value"] is not None and dm.primary.value is not None:
                tol = max(0.05, abs(float(cp["value"])) * 0.005)
                if abs(float(dm.primary.value) - float(cp["value"])) > tol:
                    errors.append(
                        f"Metric primary value mismatch for {key}: "
                        f"got {dm.primary.value}, expected {cp['value']}."
                    )

        # Secondary status, value, and meets_limit check
        if dm.secondary.status != "projected":
            if cs["status"] != dm.secondary.status:
                errors.append(
                    f"Metric secondary status mismatch for {key}: "
                    f"got '{dm.secondary.status}', expected '{cs['status']}'."
                )
            elif cs["value"] is not None and dm.secondary.value is not None:
                if abs(float(dm.secondary.value) - float(cs["value"])) > 0.05:
                    errors.append(
                        f"Metric secondary value mismatch for {key}: "
                        f"got {dm.secondary.value}%, expected {cs['value']}%."
                    )
            if cs["meets_limit"] != dm.secondary.meets_limit:
                errors.append(
                    f"Metric secondary meets_limit mismatch for {key}: "
                    f"got {dm.secondary.meets_limit}, expected {cs['meets_limit']}."
                )

    # 2. Comparisons & test-design audit
    visible_comp_ids = {t["comparison_id"] for t in dossier.get("ab_tests", [])}
    analyzed_ids = {c.comparison_id for c in plan.comparisons if c.status == "analyzed"}
    proposed_items = [c for c in plan.comparisons if c.status == "proposed"]

    for cid in sorted(visible_comp_ids):
        if cid not in analyzed_ids:
            warnings.append(
                f"Completed ab_test '{cid}' is visible by as_of but missing from comparisons_json."
            )

    if _TEST_PROPOSE_RX.search(request.question) and not proposed_items:
        warnings.append(
            "Question asks to propose/design a test, but comparisons_json has no 'proposed' entry."
        )

    if _TEST_PRICE_RX.search(request.question) and proposed_items:
        if not any(
            p.estimated_cost_usd is not None and p.fits_budget is not None
            for p in proposed_items
        ):
            warnings.append(
                "Question states test pricing, but proposed comparison omits estimated_cost_usd / fits_budget."
            )

    # 3. Creative recommendations grounding check
    valid_ids = set(dossier["valid_source_ids"])
    ad_ids = {a["ad_id"] for a in dossier["ads_catalog"]}
    for cr in plan.creative_recommendations:
        if cr.ad_variant_id is not None and cr.ad_variant_id not in ad_ids:
            errors.append(
                f"creative_recommendations references unknown ad_variant_id '{cr.ad_variant_id}'."
            )
        if cr.source_id is not None and cr.source_id not in valid_ids:
            errors.append(
                f"creative_recommendations cites invalid source_id '{cr.source_id}'."
            )
    if (
        "timestamp" in request.question.lower()
        and plan.creative_recommendations
        and not any(
            cr.reference and _TIMESTAMP_RX.search(cr.reference)
            for cr in plan.creative_recommendations
        )
    ):
        warnings.append("Question asks for a timestamp, but creative_recommendations.reference has none.")

    # 4. Rationale quality check
    if not plan.rationale or len(plan.rationale.strip()) < 20:
        errors.append("Rationale is empty or too short.")

    notes.append(
        f"decision_metrics={len(plan.decision_metrics)}, "
        f"comparisons={len(plan.comparisons)} (analyzed={len(analyzed_ids)}, proposed={len(proposed_items)}), "
        f"creative_recs={len(plan.creative_recommendations)}"
    )

    return PillarResult(
        name="Reasoning",
        status=_pillar_status(errors, warnings),
        errors=errors,
        warnings=warnings,
        notes=notes,
    )


def evaluate_decision(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
) -> PillarResult:
    ver = verify_plan(plan, request, dossier)
    errors = list(ver.hard_errors)
    warnings = list(ver.warnings)
    notes: list[str] = []

    # Validate CSV serialization contract
    row = plan.to_csv_row()
    for col in (
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ):
        val = row[col]
        if "\n" in val or "\r" in val:
            errors.append(f"Column {col} contains newline characters.")
        try:
            parsed = json.loads(val)
            if not isinstance(parsed, list):
                errors.append(f"Column {col} did not serialize to a JSON array.")
        except Exception as exc:
            errors.append(f"Column {col} invalid JSON: {exc}")

    # Soft objective dominance check within each funded scope (for cost_per_outcome)
    if request.objective == "cost_per_outcome" and plan.allocations:
        active_limits = {
            (lim["scope_id"], lim["ad_id"]): lim for lim in dossier["active_ad_limits"]
        }
        delivs_by_scope: dict[str, list[dict[str, Any]]] = {}
        for d in dossier["client_deliveries"]:
            delivs_by_scope.setdefault(d["scope_id"], []).append(d)

        alloc_by_pair = {
            (a.scope.scope_id, a.ad_variant_id): a.allocation_usd
            for a in plan.allocations
        }
        for alloc in plan.allocations:
            sid = alloc.scope.scope_id
            aid = alloc.ad_variant_id
            funded_d = next(
                (d for d in delivs_by_scope.get(sid, []) if d["ad_id"] == aid), None
            )
            if not funded_d or funded_d["primary_metric"]["value"] is None:
                continue
            funded_cpo = float(funded_d["primary_metric"]["value"])
            # Check if a strictly cheaper passing campaign ad in the SAME scope had unused capacity
            for cand in delivs_by_scope.get(sid, []):
                if cand["ad_id"] == aid or cand.get("ad_source") != "campaign":
                    continue
                if cand["secondary_metric"]["meets_limit"] is not True:
                    continue
                if cand["primary_metric"]["status"] != "confirmed" or cand["primary_metric"]["value"] is None:
                    continue
                cand_cpo = float(cand["primary_metric"]["value"])
                if cand_cpo + 0.05 < funded_cpo:
                    lim = active_limits.get((sid, cand["ad_id"]))
                    cand_alloc = alloc_by_pair.get((sid, cand["ad_id"]), 0.0)
                    cand_blocked = False
                    if lim is not None:
                        if lim.get("remaining_capacity") == 0:
                            cand_blocked = True
                        elif lim.get("max_spend_usd") is not None and cand_alloc + 1e-4 >= lim["max_spend_usd"]:
                            cand_blocked = True
                    if not cand_blocked:
                        warnings.append(
                            f"In {sid}, funded {aid} (${funded_cpo}/outcome) while cheaper passing "
                            f"{cand['ad_id']} (${cand_cpo}/outcome) appears uncapped (alloc=${cand_alloc})."
                        )

    alloc_total = sum(a.allocation_usd for a in plan.allocations)
    notes.append(
        f"allocated=${alloc_total:g}, unallocated=${plan.unallocated_budget_usd:g}, "
        f"budget=${request.budget_usd:g}, placements={len(plan.allocations)}"
    )

    return PillarResult(
        name="Decision",
        status=_pillar_status(errors, warnings),
        errors=errors,
        warnings=warnings,
        notes=notes,
    )


def evaluate_case(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
    trace: Optional[dict[str, Any]],
) -> CaseEvaluation:
    ev = evaluate_evidence(plan, request, dossier, trace)
    rs = evaluate_reasoning(plan, request, dossier)
    dc = evaluate_decision(plan, request, dossier)

    statuses = {ev.status, rs.status, dc.status}
    if "FAIL" in statuses:
        verdict = "FAIL"
    elif "WARN" in statuses:
        verdict = "WARN"
    else:
        verdict = "PASS"

    attempts_used = len(trace.get("attempts", [])) if trace else 0
    media_cnt = len(trace.get("media_inspected", [])) if trace else 0
    steps = (
        f"retrieve(as_of={request.as_of}) -> media({media_cnt}) -> "
        f"reason(attempts={attempts_used}) -> verify({dc.status})"
    )

    return CaseEvaluation(
        case_id=request.case_id,
        campaign_id=request.campaign_id,
        verdict=verdict,
        evidence=ev,
        reasoning=rs,
        decision=dc,
        attempts_used=attempts_used,
        media_assets_count=media_cnt,
        trace_steps_summary=steps,
    )


def compare_with_sample_truth(
    pred_rows: dict[str, dict[str, str]],
    truth_rows: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Compare sample predictions against dataset/sample_output.csv."""
    matched_ids = [cid for cid in truth_rows if cid in pred_rows]
    alloc_exact = 0
    unalloc_exact = 0
    cr_presence_match = 0
    comp_status_match = 0
    dm_pair_coverage = 0
    discrepancies: list[dict[str, Any]] = []

    for cid in matched_ids:
        p = pred_rows[cid]
        t = truth_rows[cid]

        p_alloc = {
            (a["ad_variant_id"], a["scope"]["scope_id"]): round(float(a["allocation_usd"]), 2)
            for a in json.loads(p["allocations_json"])
        }
        t_alloc = {
            (a["ad_variant_id"], a["scope"]["scope_id"]): round(float(a["allocation_usd"]), 2)
            for a in json.loads(t["allocations_json"])
        }
        a_ok = p_alloc == t_alloc
        alloc_exact += int(a_ok)

        p_unalloc = round(float(p["unallocated_budget_usd"]), 2)
        t_unalloc = round(float(t["unallocated_budget_usd"]), 2)
        u_ok = abs(p_unalloc - t_unalloc) <= 0.01
        unalloc_exact += int(u_ok)

        p_cr = bool(json.loads(p["creative_recommendations_json"]))
        t_cr = bool(json.loads(t["creative_recommendations_json"]))
        cr_ok = p_cr == t_cr
        cr_presence_match += int(cr_ok)

        p_comp_st = sorted(c.get("status", "") for c in json.loads(p["comparisons_json"]))
        t_comp_st = sorted(c.get("status", "") for c in json.loads(t["comparisons_json"]))
        comp_ok = p_comp_st == t_comp_st
        comp_status_match += int(comp_ok)

        p_dm_pairs = {
            (d["ad_variant_id"], d["scope"]["scope_id"])
            for d in json.loads(p["decision_metrics_json"])
        }
        t_dm_pairs = {
            (d["ad_variant_id"], d["scope"]["scope_id"])
            for d in json.loads(t["decision_metrics_json"])
        }
        dm_ok = t_dm_pairs.issubset(p_dm_pairs)
        dm_pair_coverage += int(dm_ok)

        if not (a_ok and u_ok and cr_ok and comp_ok and dm_ok):
            diffs = []
            if not a_ok:
                diffs.append(f"alloc pred={p_alloc} vs truth={t_alloc}")
            if not u_ok:
                diffs.append(f"unalloc pred={p_unalloc} vs truth={t_unalloc}")
            if not cr_ok:
                diffs.append(f"creative_rec non-empty pred={p_cr} vs truth={t_cr}")
            if not comp_ok:
                diffs.append(f"comparisons pred={p_comp_st} vs truth={t_comp_st}")
            if not dm_ok:
                missing_pairs = sorted(t_dm_pairs - p_dm_pairs)
                diffs.append(f"decision_metrics missing {len(missing_pairs)} pair(s): {missing_pairs[:3]}")
            discrepancies.append({"case_id": cid, "diffs": diffs})

    n = len(matched_ids)
    return {
        "total_compared": n,
        "alloc_exact": alloc_exact,
        "unalloc_exact": unalloc_exact,
        "cr_presence_match": cr_presence_match,
        "comp_status_match": comp_status_match,
        "dm_pair_coverage": dm_pair_coverage,
        "discrepancies": discrepancies,
    }
