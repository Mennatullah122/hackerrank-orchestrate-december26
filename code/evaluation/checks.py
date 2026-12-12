"""Independent three-pillar evaluator (Evidence, Reasoning, Decision) + sample ground-truth comparator.

Goes beyond verifier.py with:
  a. Independent baseline allocation check (catches under-filled caps like case_637 or dominated ads)
  b. Creative grounding check (verifies video timestamps against video_segment_metrics and copy against ads/media cache)
  c. Independent test math recomputation (estimated_cost_usd, available_for_test_usd, fits_budget, fits_deadline)
  d. Expanded sample ground-truth comparison (exact allocations, exact DM pairs, citation recall, creative IDs, test fields)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

from agent.schemas import CampaignPlan, ExtractedCaseRules
from config import MEDIA_CACHE_PATH
from tools.data_store import MarketingRequest
from tools.media_inspector import decide_media_inspection
from tools.metrics_engine import (
    compute_tool_allocation_and_test_math,
    parse_test_terms_from_question,
)
from tools.verifier import verify_plan

_TEST_PRICE_RX = re.compile(
    r"(\$\d+(?:\.\d+)?[^.]{0,35}\b(per[- ]arm|each arm|for each arm|arm|fee|experiment)\b|\b(per[- ]arm|setup fee|one-time fee|production fee)\b)",
    re.I,
)
_TEST_PROPOSE_RX = re.compile(
    r"\b(propose|draft|sketch|design|specify)\b.{0,50}\b(test|experiment|follow-up|a/b)\b",
    re.I,
)
_TS_PAIR_RX = re.compile(r"(\d{1,2}):(\d{2}(?:\.\d+)?)\s*[–\-—]\s*(\d{1,2}):(\d{2}(?:\.\d+)?)")
_TS_SINGLE_RX = re.compile(r"(\d{1,2}):(\d{2}(?:\.\d+)?)")
_QUOTED_RX = re.compile(r'["“]([^"”]{6,})["”]')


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


def _ts_to_ms(mins_s: str, secs_s: str) -> int:
    return int(round((int(mins_s) * 60 + float(secs_s)) * 1000))


def _load_media_cache(cache_path: Path = MEDIA_CACHE_PATH) -> dict[str, Any]:
    if not cache_path.exists():
        return {}
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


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

    # Relevance-gated media inspection check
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


def _check_creative_grounding(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
    media_cache: dict[str, Any],
    errors: list[str],
    warnings: list[str],
) -> None:
    """Verify video timestamps align with real video_segment_metrics and quoted copy exists."""
    valid_ids = set(dossier["valid_source_ids"])
    ads_by_id = {a["ad_id"]: a for a in dossier["ads_catalog"]}

    # Index all as_of-visible video segments
    segs_by_id: dict[str, dict[str, Any]] = {}
    all_segs: list[dict[str, Any]] = []
    for v in dossier.get("video_segment_metrics", []):
        for s in v.get("segments", []):
            entry = {**s, "ad_id": v.get("ad_id"), "delivery_id": v.get("delivery_id")}
            segs_by_id[s["segment_report_id"]] = entry
            all_segs.append(entry)

    # Collect searchable text corpus from ads.ad_copy + cached media descriptions
    copy_corpus_parts: list[str] = []
    for a in dossier["ads_catalog"]:
        if a.get("ad_copy"):
            copy_corpus_parts.append(a["ad_copy"].lower())
        if a.get("cta"):
            copy_corpus_parts.append(a["cta"].lower())
        for mp in (a.get("media_path") or "").splitlines():
            mp = mp.strip().replace("\\", "/")
            if mp in media_cache:
                an = media_cache[mp].get("analysis", {})
                copy_corpus_parts.append((an.get("summary") or "").lower())
                for t in an.get("on_screen_text", []) or []:
                    copy_corpus_parts.append(str(t).lower())
                for sc in an.get("video_scenes", []) or []:
                    copy_corpus_parts.append((sc.get("description") or "").lower())
                    if sc.get("on_screen_text"):
                        copy_corpus_parts.append(str(sc["on_screen_text"]).lower())
    copy_corpus = "\n".join(copy_corpus_parts)

    for cr in plan.creative_recommendations:
        if cr.ad_variant_id is not None and cr.ad_variant_id not in ads_by_id:
            errors.append(
                f"creative_recommendations references unknown ad_variant_id '{cr.ad_variant_id}'."
            )
        if cr.source_id is not None and cr.source_id not in valid_ids:
            errors.append(
                f"creative_recommendations cites invalid source_id '{cr.source_id}'."
            )

        ref = (cr.reference or "").strip()
        if ref:
            # 1. Timestamp grounding check against real as_of-visible video_segment_metrics
            m_pair = _TS_PAIR_RX.search(ref)
            if m_pair and all_segs:
                s_ms = _ts_to_ms(m_pair.group(1), m_pair.group(2))
                e_ms = _ts_to_ms(m_pair.group(3), m_pair.group(4))
                if cr.source_id and cr.source_id in segs_by_id:
                    seg = segs_by_id[cr.source_id]
                    if abs(s_ms - seg["segment_start_ms"]) > 1000 or abs(e_ms - seg["segment_end_ms"]) > 1000:
                        warnings.append(
                            f"Cited timestamp '{ref}' does not align with {cr.source_id} "
                            f"({seg['timestamp_range']})."
                        )
                else:
                    in_any = any(
                        s_ms >= seg["segment_start_ms"] - 1000
                        and e_ms <= seg["segment_end_ms"] + 1000
                        for seg in all_segs
                    )
                    if not in_any:
                        warnings.append(
                            f"Cited video timestamp '{ref}' does not fall within any as_of-visible video segment."
                        )

            # 2. Quoted/verbatim copy grounding check (when element mentions copy/sentence/headline/CTA)
            el_lower = cr.element.lower()
            if any(k in el_lower for k in ("copy", "sentence", "headline", "line", "caption")):
                # Check quoted fragments or full reference if >= 12 chars
                candidates = _QUOTED_RX.findall(ref) or ([ref] if len(ref) >= 12 and not _TS_SINGLE_RX.search(ref) else [])
                for frag in candidates:
                    norm = re.sub(r"\s+", " ", frag.strip().lower()).strip(".,;:'\"“”")
                    if len(norm) >= 12 and norm not in re.sub(r"\s+", " ", copy_corpus):
                        # Check if at least 60% of meaningful words appear
                        words = [w for w in re.findall(r"[a-z0-9]{4,}", norm)]
                        if words and sum(1 for w in words if w in copy_corpus) / len(words) < 0.6:
                            warnings.append(
                                f"Copy reference '{frag[:50]}' not found in ads.ad_copy or media descriptions."
                            )

    if (
        "timestamp" in request.question.lower()
        and plan.creative_recommendations
        and not any(
            cr.reference and _TS_SINGLE_RX.search(cr.reference)
            for cr in plan.creative_recommendations
        )
    ):
        warnings.append("Question asks for a timestamp, but creative_recommendations.reference has none.")


def _check_independent_test_math(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
    errors: list[str],
    warnings: list[str],
) -> None:
    """Independently recompute test cost, budget fit, and deadline feasibility from question + DB."""
    proposed_items = [c for c in plan.comparisons if c.status == "proposed"]
    sec_windows = [
        d["secondary_metric"]["window_days"]
        for d in dossier["client_deliveries"]
        if d["secondary_metric"].get("window_days") is not None
    ]
    win_days = max(sec_windows) if sec_windows else None
    parsed = parse_test_terms_from_question(
        request.question, request.as_of, default_window_days=win_days
    )

    if parsed["per_arm_cost_usd"] is not None:
        expected_cost = round(
            parsed["num_arms"] * parsed["per_arm_cost_usd"] + parsed["one_time_fee_usd"], 2
        )
        expected_avail = round(float(plan.unallocated_budget_usd), 2)
        expected_fit = expected_avail + 1e-6 >= expected_cost
        if not proposed_items:
            warnings.append(
                f"Question specifies test pricing (expected est_cost=${expected_cost:g}), "
                "but comparisons_json has no 'proposed' entry."
            )
        else:
            for p in proposed_items:
                if p.estimated_cost_usd is None or p.fits_budget is None:
                    warnings.append(
                        f"Proposed comparison omits estimated_cost_usd/fits_budget "
                        f"(independent calc: cost=${expected_cost:g}, avail=${expected_avail:g}, fits={expected_fit})."
                    )
                else:
                    if abs(float(p.estimated_cost_usd) - expected_cost) > 0.05:
                        warnings.append(
                            f"Proposed estimated_cost_usd={p.estimated_cost_usd} differs from "
                            f"independent recomputation ${expected_cost:g}."
                        )
                    if p.available_for_test_usd is not None and abs(float(p.available_for_test_usd) - expected_avail) > 0.05:
                        errors.append(
                            f"Proposed available_for_test_usd={p.available_for_test_usd} != "
                            f"unallocated_budget_usd={expected_avail}."
                        )
                    if p.fits_budget != expected_fit:
                        errors.append(
                            f"Proposed fits_budget={p.fits_budget} inconsistent with independent "
                            f"calc (avail=${expected_avail:g} vs cost=${expected_cost:g} -> {expected_fit})."
                        )
    elif _TEST_PRICE_RX.search(request.question) and proposed_items:
        if not any(
            p.estimated_cost_usd is not None and p.fits_budget is not None
            for p in proposed_items
        ):
            warnings.append(
                "Question states test pricing, but proposed comparison omits estimated_cost_usd / fits_budget."
            )

    if parsed["result_deadline"] and proposed_items and win_days is not None:
        deliv_d = parsed["delivery_days"] or 0
        try:
            as_of_d = date.fromisoformat(request.as_of)
            ddl_d = date.fromisoformat(parsed["result_deadline"])
            earliest = as_of_d + timedelta(days=deliv_d + win_days)
            expected_ddl_fit = earliest <= ddl_d
            for p in proposed_items:
                if p.fits_deadline is None:
                    warnings.append(
                        f"Question gives test deadline {parsed['result_deadline']}, but proposed comparison "
                        f"omits fits_deadline (independent earliest settle {earliest.isoformat()} -> {expected_ddl_fit})."
                    )
                elif p.fits_deadline != expected_ddl_fit:
                    warnings.append(
                        f"Proposed fits_deadline={p.fits_deadline} differs from independent calc "
                        f"(as_of+{deliv_d}+{win_days}d={earliest.isoformat()} vs {parsed['result_deadline']} -> {expected_ddl_fit})."
                    )
        except ValueError:
            pass


def evaluate_reasoning(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
    media_cache: dict[str, Any],
) -> PillarResult:
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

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

        is_hidden_net_val = (
            request.objective == "net_value"
            and request.outcome_value_usd is None
            and cp["status"] == "unavailable"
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

    # 2. Comparisons & independent test-math audit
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

    _check_independent_test_math(plan, request, dossier, errors, warnings)

    # 3. Creative grounding audit
    _check_creative_grounding(plan, request, dossier, media_cache, errors, warnings)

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
    trace: Optional[dict[str, Any]],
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

    # Independent baseline allocation check (catches under-filled caps like case_637 & dominated ads like case_09)
    ev_sum = trace.get("evidence_summary", {}) if trace else {}
    raw_rules = ev_sum.get("extracted_rules")
    rules = ExtractedCaseRules.model_validate(raw_rules) if raw_rules else ExtractedCaseRules()
    has_active_rule = bool(
        rules.min_confirmed_outcomes
        or rules.excluded_ad_ids
        or rules.excluded_scope_ids
        or rules.full_budget_exclusive_alternative
        or rules.require_positive_net_value
        or rules.zero_rollout_hold
    )

    indep = compute_tool_allocation_and_test_math(request, dossier, rules)
    indep_alloc_map = {
        (a["ad_variant_id"], a["scope"]["scope_id"]): round(float(a["allocation_usd"]), 2)
        for a in indep["tool_recommended_allocations"]
    }
    plan_alloc_map = {
        (a.ad_variant_id, a.scope.scope_id): round(float(a.allocation_usd), 2)
        for a in plan.allocations
    }
    indep_total = round(sum(indep_alloc_map.values()), 2)
    plan_total = round(sum(plan_alloc_map.values()), 2)

    if abs(plan_total - indep_total) > 0.05:
        warnings.append(
            f"Independent baseline allocation total is ${indep_total:g} "
            f"(plan allocated ${plan_total:g}, leaving ${plan.unallocated_budget_usd:g} unallocated vs "
            f"baseline ${indep['tool_unallocated_budget_usd']:g}) — possible under-filled cap."
        )
    elif plan_alloc_map != indep_alloc_map and not has_active_rule:
        warnings.append(
            f"Plan allocation {plan_alloc_map} differs from independent baseline {indep_alloc_map} "
            "without an extracted rule override."
        )

    notes.append(
        f"allocated=${plan_total:g}, unallocated=${plan.unallocated_budget_usd:g}, "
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
    media_cache: Optional[dict[str, Any]] = None,
) -> CaseEvaluation:
    mc = media_cache if media_cache is not None else _load_media_cache()
    ev = evaluate_evidence(plan, request, dossier, trace)
    rs = evaluate_reasoning(plan, request, dossier, mc)
    dc = evaluate_decision(plan, request, dossier, trace)

    statuses = {ev.status, rs.status, dc.status}
    if "FAIL" in statuses:
        verdict = "FAIL"
    elif "WARN" in statuses:
        verdict = "WARN"
    else:
        verdict = "PASS"

    attempts_used = len(trace.get("attempts", [])) if trace else 0
    media_cnt = len(trace.get("media_inspected", [])) if trace else 0
    ev_sum = trace.get("evidence_summary", {}) if trace else {}
    rule_tag = "+rules" if ev_sum.get("rule_extraction_triggered") else ""
    steps = (
        f"retrieve(as_of={request.as_of}) -> media({media_cnt}){rule_tag} -> "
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
    """Expanded ground-truth benchmark against dataset/sample_output.csv."""
    matched_ids = [cid for cid in truth_rows if cid in pred_rows]
    alloc_exact = 0
    unalloc_exact = 0
    dm_pair_exact = 0
    dm_pair_coverage = 0
    cr_presence_match = 0
    cr_ad_id_match = 0
    cr_truth_nonempty = 0
    comp_status_match = 0
    test_fields_match = 0
    test_fields_total = 0

    total_truth_refs = 0
    total_recalled_refs = 0
    per_case_recalls: list[float] = []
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

        p_dm_pairs = {
            (d["ad_variant_id"], d["scope"]["scope_id"])
            for d in json.loads(p["decision_metrics_json"])
        }
        t_dm_pairs = {
            (d["ad_variant_id"], d["scope"]["scope_id"])
            for d in json.loads(t["decision_metrics_json"])
        }
        dm_exact_ok = p_dm_pairs == t_dm_pairs
        dm_cov_ok = t_dm_pairs.issubset(p_dm_pairs)
        dm_pair_exact += int(dm_exact_ok)
        dm_pair_coverage += int(dm_cov_ok)

        # Citation recall
        p_ref_ids = {r["source_id"] for r in json.loads(p["evidence_refs_json"])}
        t_ref_ids = {r["source_id"] for r in json.loads(t["evidence_refs_json"])}
        recalled = len(t_ref_ids & p_ref_ids)
        total_truth_refs += len(t_ref_ids)
        total_recalled_refs += recalled
        case_recall = recalled / len(t_ref_ids) if t_ref_ids else 1.0
        per_case_recalls.append(case_recall)

        # Creative recommendations presence & ad_variant_id match
        p_crs = json.loads(p["creative_recommendations_json"])
        t_crs = json.loads(t["creative_recommendations_json"])
        cr_pres_ok = bool(p_crs) == bool(t_crs)
        cr_presence_match += int(cr_pres_ok)
        cr_ad_ok = True
        if t_crs:
            cr_truth_nonempty += 1
            p_cr_ads = {c.get("ad_variant_id") for c in p_crs}
            t_cr_ads = {c.get("ad_variant_id") for c in t_crs}
            cr_ad_ok = t_cr_ads.issubset(p_cr_ads)
            cr_ad_id_match += int(cr_ad_ok)

        # Comparisons status & test cost/budget fields
        p_comps = json.loads(p["comparisons_json"])
        t_comps = json.loads(t["comparisons_json"])
        p_comp_st = sorted(c.get("status", "") for c in p_comps)
        t_comp_st = sorted(c.get("status", "") for c in t_comps)
        comp_ok = p_comp_st == t_comp_st
        comp_status_match += int(comp_ok)

        test_ok = True
        t_priced = [c for c in t_comps if c.get("estimated_cost_usd") is not None]
        if t_priced:
            test_fields_total += 1
            tp = t_priced[0]
            p_priced = [c for c in p_comps if c.get("status") == "proposed"]
            if p_priced:
                pp = p_priced[0]
                test_ok = (
                    pp.get("estimated_cost_usd") == tp.get("estimated_cost_usd")
                    and pp.get("available_for_test_usd") == tp.get("available_for_test_usd")
                    and pp.get("fits_budget") == tp.get("fits_budget")
                )
            else:
                test_ok = False
            test_fields_match += int(test_ok)

        if not (a_ok and u_ok and dm_exact_ok and cr_pres_ok and cr_ad_ok and comp_ok and test_ok):
            diffs = []
            if not a_ok:
                diffs.append(f"alloc pred={p_alloc} vs truth={t_alloc}")
            if not u_ok:
                diffs.append(f"unalloc pred={p_unalloc} vs truth={t_unalloc}")
            if not dm_exact_ok:
                missing_p = sorted(t_dm_pairs - p_dm_pairs)
                extra_p = sorted(p_dm_pairs - t_dm_pairs)
                diffs.append(f"dm_pairs missing={missing_p[:3]} extra={extra_p[:3]}")
            if not cr_pres_ok or not cr_ad_ok:
                diffs.append(f"creative_rec pred={[(c.get('ad_variant_id'), c.get('element')) for c in p_crs]} vs truth={[(c.get('ad_variant_id'), c.get('element')) for c in t_crs]}")
            if not comp_ok:
                diffs.append(f"comparisons pred={p_comp_st} vs truth={t_comp_st}")
            if not test_ok:
                diffs.append(f"test_fields mismatch pred={p_comps} vs truth={t_priced}")
            discrepancies.append({"case_id": cid, "diffs": diffs})

    n = len(matched_ids)
    micro_recall = (100.0 * total_recalled_refs / total_truth_refs) if total_truth_refs else 100.0
    mean_recall = (100.0 * sum(per_case_recalls) / len(per_case_recalls)) if per_case_recalls else 100.0

    return {
        "total_compared": n,
        "alloc_exact": alloc_exact,
        "unalloc_exact": unalloc_exact,
        "dm_pair_exact": dm_pair_exact,
        "dm_pair_coverage": dm_pair_coverage,
        "citation_recall_micro_pct": round(micro_recall, 1),
        "citation_recall_mean_pct": round(mean_recall, 1),
        "total_recalled_refs": total_recalled_refs,
        "total_truth_refs": total_truth_refs,
        "cr_presence_match": cr_presence_match,
        "cr_ad_id_match": cr_ad_id_match,
        "cr_truth_nonempty": cr_truth_nonempty,
        "comp_status_match": comp_status_match,
        "test_fields_match": test_fields_match,
        "test_fields_total": test_fields_total,
        "discrepancies": discrepancies,
    }
