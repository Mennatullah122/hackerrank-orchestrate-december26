"""Deterministic verification layer for CampaignPlan outputs.

Checks hard contract invariants (budget reconciliation, scope eligibility, campaign ad source,
scope/active ad caps, confirmed guardrail clearance, valid as_of citations, JSON structure)
without overriding LLM reasoning on nuanced/question-specific rules.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re
from typing import Any

from agent.schemas import CampaignPlan
from tools.data_store import MarketingRequest

_TEST_PROPOSE_RX = re.compile(
    r"(\b(propose|draft|sketch|design|specify|recommend)\b[^.]{0,65}\b(test|experiment|follow-up|a/b|opening[- ]shot|opening edit)\b|"
    r"\bwrite a testable sentence\b)",
    re.I,
)
_CREATIVE_TEST_CUE_RX = re.compile(
    r"\b(copy|sentence|wording|message|opening|opener|scene|shot|video|image|still|"
    r"framing|cup|creative|headline|cta|visual|hook|cut|text|brief)\b",
    re.I,
)


@dataclass
class VerificationResult:
    passed: bool
    hard_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "hard_errors": self.hard_errors,
            "warnings": self.warnings,
        }


def verify_plan(
    plan: CampaignPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
) -> VerificationResult:
    """Validate a CampaignPlan against the request and as_of-filtered evidence dossier."""
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Case ID match
    if plan.case_id != request.case_id:
        errors.append(
            f"case_id mismatch: got '{plan.case_id}', expected '{request.case_id}'."
        )

    # 2. Budget reconciliation
    if plan.unallocated_budget_usd < -1e-6:
        errors.append(
            f"unallocated_budget_usd cannot be negative ({plan.unallocated_budget_usd})."
        )

    alloc_sum = 0.0
    seen_pairs: set[tuple[str, str]] = set()
    scope_alloc_totals: dict[str, float] = defaultdict(float)

    scopes_by_id = {s["scope_id"]: s for s in dossier["case_scopes"]}
    ads_by_id = {a["ad_id"]: a for a in dossier["ads_catalog"]}
    active_limits = {
        (lim["scope_id"], lim["ad_id"]): lim for lim in dossier["active_ad_limits"]
    }

    # Index client delivery evidence by (scope_id, ad_id)
    delivs_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for d in dossier["client_deliveries"]:
        delivs_by_pair[(d["scope_id"], d["ad_id"])].append(d)
    pooled_by_pair = {
        (p["scope_id"], p["ad_id"]): p
        for p in dossier.get("pooled_multi_delivery_pairs", [])
    }

    for alloc in plan.allocations:
        aid = alloc.ad_variant_id
        sid = alloc.scope.scope_id
        amt = alloc.allocation_usd

        if amt <= 0:
            errors.append(
                f"Allocation for ({aid}, {sid}) must be strictly positive, got {amt}."
            )
        alloc_sum += amt
        scope_alloc_totals[sid] += amt

        if (aid, sid) in seen_pairs:
            errors.append(f"Duplicate allocation entry for ({aid}, {sid}).")
        seen_pairs.add((aid, sid))

        # 3. Scope eligibility check
        scope = scopes_by_id.get(sid)
        if scope is None:
            errors.append(
                f"Allocated scope_id '{sid}' does not belong to case '{request.case_id}'."
            )
        elif scope.get("eligible") != 1:
            errors.append(
                f"Allocated scope_id '{sid}' is NOT eligible (eligible={scope.get('eligible')})."
            )

        # 4. Ad source check (cannot fund peer ads or unknown ads)
        ad = ads_by_id.get(aid)
        if ad is None:
            errors.append(f"Allocated ad_variant_id '{aid}' not found in campaign ads.")
        elif ad.get("ad_source") != "campaign":
            errors.append(
                f"Allocated ad_variant_id '{aid}' has ad_source='{ad.get('ad_source')}'; "
                "only 'campaign' ads may be funded."
            )

        # 5. Active ad-specific limit check (effective_on <= as_of)
        lim = active_limits.get((sid, aid))
        if lim is not None:
            if lim["max_spend_usd"] is not None and amt > lim["max_spend_usd"] + 1e-6:
                errors.append(
                    f"Allocation ${amt} for ({aid}, {sid}) exceeds active ad limit "
                    f"{lim['limit_id']} max_spend_usd=${lim['max_spend_usd']}."
                )
            if lim["remaining_capacity"] is not None and lim["remaining_capacity"] == 0:
                errors.append(
                    f"Allocated ({aid}, {sid}) has active ad limit {lim['limit_id']} "
                    "with remaining_capacity=0."
                )

        # 6. Historical confirmation & secondary guardrail check for funded placement
        pair_delivs = delivs_by_pair.get((sid, aid), [])
        if not pair_delivs:
            has_passing_in_scope = any(
                d["scope_id"] == sid
                and d.get("ad_source") == "campaign"
                and d["primary_metric"]["status"] == "confirmed"
                and d["secondary_metric"]["status"] == "confirmed"
                and d["secondary_metric"]["meets_limit"] is True
                for d in dossier["client_deliveries"]
            )
            if has_passing_in_scope or dossier["client_deliveries"]:
                errors.append(
                    f"Allocated ({aid}, {sid}) has NO historical delivery by as_of={request.as_of}; "
                    "only allocate to ads with confirmed historical performance in that scope."
                )
            else:
                warnings.append(
                    f"Allocated ({aid}, {sid}) has no historical delivery by as_of={request.as_of}."
                )
        else:
            if (sid, aid) in pooled_by_pair:
                sec = pooled_by_pair[(sid, aid)]["secondary_metric"]
                prim = pooled_by_pair[(sid, aid)]["primary_metric"]
            else:
                sec = pair_delivs[0]["secondary_metric"]
                prim = pair_delivs[0]["primary_metric"]

            if sec["status"] != "confirmed":
                errors.append(
                    f"Allocated ({aid}, {sid}) secondary metric '{sec['name']}' is "
                    f"'{sec['status']}' (not confirmed by as_of={request.as_of})."
                )
            elif sec["meets_limit"] is False:
                errors.append(
                    f"Allocated ({aid}, {sid}) FAILS secondary limit: "
                    f"{sec['value']}% does not satisfy {sec['operator']} {sec['limit']}%."
                )
            if prim["status"] == "pending":
                errors.append(
                    f"Allocated ({aid}, {sid}) primary outcome is still pending by as_of={request.as_of}."
                )

    # Check scope-level max_spend_usd caps
    for sid, total_amt in scope_alloc_totals.items():
        scope = scopes_by_id.get(sid)
        if scope and scope.get("max_spend_usd") is not None:
            if total_amt > scope["max_spend_usd"] + 1e-6:
                errors.append(
                    f"Total allocation ${total_amt} in scope '{sid}' exceeds scope "
                    f"max_spend_usd=${scope['max_spend_usd']}."
                )

    # Exact budget reconciliation check
    total_accounted = alloc_sum + plan.unallocated_budget_usd
    if abs(total_accounted - request.budget_usd) > 1e-4:
        errors.append(
            f"Budget does not reconcile: sum(allocations)={alloc_sum} + "
            f"unallocated={plan.unallocated_budget_usd} = {total_accounted}, "
            f"expected budget_usd={request.budget_usd}."
        )

    # 7. Evidence reference validation (no hallucinated or post-cutoff IDs)
    valid_ids = set(dossier["valid_source_ids"])
    if not plan.evidence_refs:
        errors.append("evidence_refs_json must not be empty.")
    else:
        for ref in plan.evidence_refs:
            if ref.source_id not in valid_ids:
                errors.append(
                    f"Invalid or post-cutoff evidence source_id '{ref.source_id}'."
                )

    # 8. Decision metrics sanity & arithmetic cross-checks against dossier
    if not plan.decision_metrics and dossier["client_deliveries"]:
        errors.append("decision_metrics_json is empty despite available client deliveries.")
    is_hidden_net_val = (
        request.objective == "net_value" and request.outcome_value_usd is None
    )
    for dm in plan.decision_metrics:
        if dm.secondary.operator != request.secondary_operator:
            errors.append(
                f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) secondary "
                f"operator '{dm.secondary.operator}' != request '{request.secondary_operator}'."
            )
        if abs(dm.secondary.limit - request.secondary_limit_pct) > 1e-4:
            errors.append(
                f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) secondary "
                f"limit {dm.secondary.limit} != request {request.secondary_limit_pct}."
            )
        if dm.secondary.status == "confirmed" and dm.secondary.meets_limit is None:
            errors.append(
                f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) has "
                "confirmed secondary status but meets_limit is null."
            )
        if dm.secondary.status in ("pending", "unavailable") and dm.secondary.meets_limit is not None:
            errors.append(
                f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) has "
                f"secondary status '{dm.secondary.status}' so meets_limit must be null."
            )

        # Cross-check computed primary & secondary metrics against dossier when delivery exists
        pair_key = (dm.scope.scope_id, dm.ad_variant_id)
        pair_delivs = delivs_by_pair.get(pair_key, [])
        if pair_delivs:
            src = pooled_by_pair.get(pair_key, pair_delivs[0])
            cp = src["primary_metric"]
            cs = src["secondary_metric"]

            if not is_hidden_net_val and dm.primary.status != "projected":
                if cp["status"] != dm.primary.status:
                    errors.append(
                        f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) primary "
                        f"status '{dm.primary.status}' != dossier '{cp['status']}'."
                    )
                elif cp["value"] is not None and dm.primary.value is not None:
                    tol = max(0.05, abs(float(cp["value"])) * 0.005)
                    if abs(float(dm.primary.value) - float(cp["value"])) > tol:
                        errors.append(
                            f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) primary "
                            f"value {dm.primary.value} != dossier {cp['value']}."
                        )

            if dm.secondary.status != "projected":
                if cs["status"] != dm.secondary.status:
                    errors.append(
                        f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) secondary "
                        f"status '{dm.secondary.status}' != dossier '{cs['status']}'."
                    )
                elif cs["value"] is not None and dm.secondary.value is not None:
                    if abs(float(dm.secondary.value) - float(cs["value"])) > 0.05:
                        errors.append(
                            f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) secondary "
                            f"value {dm.secondary.value}% != dossier {cs['value']}%."
                        )
                if cs["meets_limit"] != dm.secondary.meets_limit:
                    errors.append(
                        f"decision_metrics ({dm.ad_variant_id}, {dm.scope.scope_id}) secondary "
                        f"meets_limit={dm.secondary.meets_limit} != dossier {cs['meets_limit']}."
                    )

    # 9. Comparisons contract checks
    visible_comp_ids = {t["comparison_id"] for t in dossier.get("ab_tests", [])}
    analyzed_comp_ids = set()
    for comp in plan.comparisons:
        if comp.status == "analyzed":
            if not comp.comparison_id:
                errors.append("Analyzed comparison is missing comparison_id.")
            elif comp.comparison_id not in visible_comp_ids:
                errors.append(
                    f"Analyzed comparison_id '{comp.comparison_id}' not found in as_of-visible ab_tests."
                )
            else:
                analyzed_comp_ids.add(comp.comparison_id)
            if not comp.finding:
                errors.append(
                    f"Analyzed comparison '{comp.comparison_id}' is missing 'finding'."
                )
        elif comp.status == "proposed":
            if comp.comparison_id is not None:
                errors.append(
                    f"Proposed comparison must have comparison_id=null, got '{comp.comparison_id}'."
                )
            if not comp.decision_rule:
                errors.append("Proposed comparison is missing 'decision_rule'.")
            if (
                comp.available_for_test_usd is not None
                and abs(comp.available_for_test_usd - plan.unallocated_budget_usd) > 1e-4
            ):
                errors.append(
                    f"Proposed comparison available_for_test_usd={comp.available_for_test_usd} "
                    f"does not match unallocated_budget_usd={plan.unallocated_budget_usd}."
                )
            if (
                comp.estimated_cost_usd is not None
                and comp.available_for_test_usd is not None
                and comp.fits_budget is not None
            ):
                expected_fit = comp.available_for_test_usd + 1e-6 >= comp.estimated_cost_usd
                if comp.fits_budget != expected_fit:
                    errors.append(
                        f"Proposed comparison fits_budget={comp.fits_budget} inconsistent with "
                        f"available={comp.available_for_test_usd} vs estimated={comp.estimated_cost_usd}."
                    )

    if visible_comp_ids and not analyzed_comp_ids:
        warnings.append(
            f"Case has visible completed ab_tests {sorted(visible_comp_ids)} "
            "but comparisons_json has no 'analyzed' entry."
        )

    proposed_comps = [c for c in plan.comparisons if c.status == "proposed"]
    if _TEST_PROPOSE_RX.search(request.question) and not proposed_comps:
        errors.append(
            "Question explicitly asks to propose/design/specify a follow-up test, so "
            "comparisons_json MUST include a status='proposed' entry (even when a "
            "status='analyzed' entry is also present)."
        )

    if proposed_comps and not plan.creative_recommendations:
        test_text = " ".join(
            [request.question]
            + [v for c in proposed_comps for v in (c.varied + c.arms)]
        )
        if _CREATIVE_TEST_CUE_RX.search(test_text):
            errors.append(
                "Proposed comparison tests a copy/creative change, so "
                "creative_recommendations_json MUST include the corresponding concrete edit entry."
            )

    # 10. Creative recommendation source_id validation
    for cr in plan.creative_recommendations:
        if cr.source_id is not None and cr.source_id not in valid_ids:
            errors.append(
                f"creative_recommendations source_id '{cr.source_id}' not in as_of-visible records."
            )

    if not plan.rationale or not plan.rationale.strip():
        errors.append("rationale must not be empty.")

    return VerificationResult(
        passed=(len(errors) == 0),
        hard_errors=errors,
        warnings=warnings,
    )
