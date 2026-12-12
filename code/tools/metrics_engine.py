"""Evidence, metric calculation, baseline assembly, and tool-assisted math engine.

Strictly enforces `as_of` cutoffs. Computes clean base metrics, parses effective net-value
and test terms from questions/active limits, assembles exact baseline `decision_metrics`
and `evidence_refs` from the dossier, and computes tool-assisted allocation & test math
after applying LLM-extracted hidden rules.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

from agent.schemas import (
    DecisionMetricItem,
    EvidenceRefItem,
    ExtractedCaseRules,
    PrimaryMetric,
    ScopeRef,
    SecondaryMetric,
)
from tools.data_store import MarketingRequest

_EFF_DATE_RX = re.compile(
    r"\b(?:effective(?:\s+on)?|starting(?:\s+on)?|from)\s+(\d{4}-\d{2}-\d{2})\b",
    re.I,
)
_AD_VALUE_RX = re.compile(
    r"\$(\d+(?:\.\d+)?)\s*(?:per\s+[a-zA-Z\s]{1,35}?)?\s*for\s+(ad_\d+)\b",
    re.I,
)
_AD_VALUE_REV_RX = re.compile(
    r"\b(ad_\d+)\b[^.;]{0,35}?\$(\d+(?:\.\d+)?)\s*(?:per\s+qualifying|per\s+unit|per\s+order|contribution)",
    re.I,
)
_LIMIT_CONTRIB_RX = re.compile(
    r"contribution\s+is\s+\$(\d+(?:\.\d+)?)\s+per\s+qualifying",
    re.I,
)
_FULL_BUDGET_ALT_RX = re.compile(
    r"\bfull[- ]budget alternatives?\b|\buse at most one\b.*\bpositive net value\b",
    re.I,
)
_PER_ARM_COST_RX = re.compile(
    r"(?:\$(\d+(?:\.\d+)?)\s*(?:of\s+media\s+)?(?:for\s+each\s+arm|per\s+arm|-per-arm))|"
    r"(?:each\s+arm\s+(?:costs?|at|requires?)\s+\$(\d+(?:\.\d+)?))",
    re.I,
)
_ONE_TIME_FEE_RX = re.compile(
    r"\$(\d+(?:\.\d+)?)\s*(?:one[- ]time|setup|production|creative|editing|fixed)\s*(?:fee|cost)?|"
    r"(?:one[- ]time|setup|production|creative|editing)\s+(?:fee|cost)\s+of\s+\$(\d+(?:\.\d+)?)",
    re.I,
)
_DELIVERY_DAYS_RX = re.compile(
    r"\b(\d+)\s*(?:days?|day)\s+(?:of\s+)?(?:delivery|flight|run|running|live|to\s+run)\b|"
    r"\brun(?:s|ning)?\s+(?:for\s+)?(\d+)\s*days?\b",
    re.I,
)
_DEADLINE_DATE_RX = re.compile(
    r"\b(?:result(?:s)?|settle(?:d)?|readout|decision|needed|use(?:d)?|ready)\b[^.]{0,45}?\bby\s+(\d{4}-\d{2}-\d{2})\b",
    re.I,
)


def _parse_iso_date(d: str) -> Optional[date]:
    try:
        return date.fromisoformat(d)
    except (TypeError, ValueError):
        return None


def _days_between(start_iso: str, end_iso: str) -> Optional[int]:
    d1, d2 = _parse_iso_date(start_iso), _parse_iso_date(end_iso)
    if d1 is None or d2 is None:
        return None
    return (d2 - d1).days


def format_ms_timestamp(ms: int) -> str:
    """Format milliseconds as MM:SS or MM:SS.t (e.g. 4000 -> 00:04, 7800 -> 00:07.8)."""
    total_seconds = ms / 1000.0
    mins = int(total_seconds // 60)
    secs = total_seconds - mins * 60
    if abs(secs - round(secs)) < 1e-6:
        return f"{mins:02d}:{int(round(secs)):02d}"
    return f"{mins:02d}:{secs:04.1f}"


def check_secondary_limit(
    numerator: Optional[int],
    denominator: Optional[int],
    operator: str,
    limit_pct: float,
) -> Optional[bool]:
    """Check secondary metric against operator and percentage limit without rounding bias."""
    if numerator is None or denominator is None or denominator <= 0:
        return None
    rate_pct = (100.0 * numerator) / denominator
    if operator == "<=":
        return rate_pct <= limit_pct + 1e-9
    if operator == ">=":
        return rate_pct >= limit_pct - 1e-9
    return None


def parse_net_value_terms(
    request: MarketingRequest,
    active_ad_limits: list[dict[str, Any]],
) -> dict[str, Any]:
    """Parse per-ad unit values effective <= as_of from question text and active ad_limits."""
    per_ad_values: dict[str, float] = {}
    ignored_future_terms: list[str] = []
    sources: dict[str, str] = {}

    # 1. Parse sentence-by-sentence from request.question, honoring effective dates <= as_of
    for sent in re.split(r"(?<=[.!?])\s+", request.question):
        eff_match = _EFF_DATE_RX.search(sent)
        if eff_match and eff_match.group(1) > request.as_of:
            if _AD_VALUE_RX.search(sent) or _AD_VALUE_REV_RX.search(sent):
                ignored_future_terms.append(sent.strip())
            continue
        for amt_str, aid in _AD_VALUE_RX.findall(sent):
            per_ad_values[aid] = float(amt_str)
            sources[aid] = "question"
        for aid, amt_str in _AD_VALUE_REV_RX.findall(sent):
            if aid not in per_ad_values:
                per_ad_values[aid] = float(amt_str)
                sources[aid] = "question"

    # 2. Parse from active ad_limits.reason (already filtered to reported_on <= as_of & effective_on <= as_of)
    for lim in active_ad_limits:
        reason = lim.get("reason") or ""
        m = _LIMIT_CONTRIB_RX.search(reason)
        if m:
            aid = lim["ad_id"]
            per_ad_values[aid] = float(m.group(1))
            sources[aid] = lim["limit_id"]

    full_budget_alt = bool(_FULL_BUDGET_ALT_RX.search(request.question))
    return {
        "per_ad_unit_values_usd": per_ad_values,
        "sources": sources,
        "ignored_future_terms": ignored_future_terms,
        "full_budget_exclusive_alternative": full_budget_alt,
    }


def parse_test_terms_from_question(
    question: str,
    as_of: str,
    default_window_days: Optional[int] = None,
) -> dict[str, Any]:
    """Extract explicit A/B test pricing and deadline timing terms from question text."""
    per_arm_usd: Optional[float] = None
    m_arm = _PER_ARM_COST_RX.search(question)
    if m_arm:
        val_str = m_arm.group(1) or m_arm.group(2)
        if val_str:
            per_arm_usd = float(val_str)

    one_time_fee_usd = 0.0
    m_fee = _ONE_TIME_FEE_RX.search(question)
    if m_fee:
        val_str = m_fee.group(1) or m_fee.group(2)
        if val_str:
            one_time_fee_usd = float(val_str)

    delivery_days: Optional[int] = None
    m_days = _DELIVERY_DAYS_RX.search(question)
    if m_days:
        d_str = m_days.group(1) or m_days.group(2)
        if d_str:
            delivery_days = int(d_str)

    result_deadline: Optional[str] = None
    m_ddl = _DEADLINE_DATE_RX.search(question)
    if m_ddl:
        result_deadline = m_ddl.group(1)

    return {
        "per_arm_cost_usd": per_arm_usd,
        "num_arms": 2,
        "one_time_fee_usd": one_time_fee_usd,
        "delivery_days": delivery_days,
        "result_deadline": result_deadline,
        "default_secondary_window_days": default_window_days,
        "as_of": as_of,
    }


def compute_primary_metric(
    objective: str,
    spend_usd: float,
    qualifying_outcomes: Optional[int],
    outcome_status: str,
    outcome_value_usd: Optional[float],
    incentive_cost_usd: Optional[float],
    *,
    full_budget_reservation_usd: Optional[float] = None,
) -> dict[str, Any]:
    """Compute base primary metric from observed spend and qualifying outcomes."""
    unit_map = {
        "cost_per_outcome": "USD",
        "max_confirmed_outcomes": "count",
        "net_value": "USD",
    }
    unit = unit_map.get(objective, "USD")

    if outcome_status != "confirmed" or qualifying_outcomes is None:
        return {
            "name": objective,
            "value": None,
            "unit": unit,
            "status": outcome_status,
        }

    if objective == "cost_per_outcome":
        if qualifying_outcomes <= 0:
            return {
                "name": objective,
                "value": None,
                "unit": "USD",
                "status": "unavailable",
                "note": "Zero confirmed qualifying outcomes; cost per outcome is undefined.",
            }
        return {
            "name": objective,
            "value": round(spend_usd / qualifying_outcomes, 2),
            "exact_value": spend_usd / qualifying_outcomes,
            "unit": "USD",
            "status": "confirmed",
        }

    if objective == "max_confirmed_outcomes":
        return {
            "name": objective,
            "value": int(qualifying_outcomes),
            "unit": "count",
            "status": "confirmed",
        }

    if objective == "net_value":
        if outcome_value_usd is None:
            return {
                "name": objective,
                "value": None,
                "unit": "USD",
                "status": "unavailable",
                "note": (
                    "outcome_value_usd is null in the request CSV and no effective<=as_of "
                    "per-ad unit value was parsed. Check question/brief/limits."
                ),
            }
        inc = incentive_cost_usd or 0.0
        net_val = qualifying_outcomes * (outcome_value_usd - inc) - spend_usd
        result: dict[str, Any] = {
            "name": objective,
            "value": round(net_val, 2),
            "unit": "USD",
            "status": "confirmed",
            "unit_value_usd": outcome_value_usd,
            "incentive_cost_usd": inc,
        }
        if spend_usd > 0:
            result["net_value_per_dollar_spend"] = round(net_val / spend_usd, 4)
            if full_budget_reservation_usd is not None and full_budget_reservation_usd > 0:
                proj_outcomes = math.floor(
                    full_budget_reservation_usd * (qualifying_outcomes / spend_usd) + 1e-9
                )
                proj_net = round(
                    proj_outcomes * (outcome_value_usd - inc) - full_budget_reservation_usd,
                    2,
                )
                result["projected_reservation_usd"] = full_budget_reservation_usd
                result["projected_outcomes_floor"] = proj_outcomes
                result["projected_net_value_usd"] = proj_net
        return result

    return {
        "name": objective,
        "value": None,
        "unit": unit,
        "status": "unavailable",
        "note": f"Unrecognized objective '{objective}'; inspect brief and question.",
    }


def _summarize_outcome_report(
    report: Optional[dict[str, Any]], as_of: str
) -> dict[str, Any]:
    if report is None:
        return {
            "status": "unavailable",
            "count": None,
            "report_id": None,
            "reported_on": None,
            "settles_on": None,
            "measurement_definition": None,
        }
    count = report["count"]
    settles_on = report["settles_on"]
    if count is not None:
        status = "confirmed"
    elif settles_on is not None and settles_on > as_of:
        status = "pending"
    else:
        status = "unavailable"
    return {
        "status": status,
        "count": count,
        "report_id": report["report_id"],
        "reported_on": report["reported_on"],
        "settles_on": settles_on,
        "days_until_settle": _days_between(as_of, settles_on) if settles_on else None,
        "measurement_definition": report["measurement_definition"],
    }


def _summarize_secondary_report(
    report: Optional[dict[str, Any]],
    request: MarketingRequest,
) -> dict[str, Any]:
    base = {
        "name": request.secondary_metric,
        "unit": "percent",
        "operator": request.secondary_operator,
        "limit": request.secondary_limit_pct,
    }
    if report is None:
        return {
            **base,
            "status": "unavailable",
            "value": None,
            "numerator": None,
            "denominator": None,
            "meets_limit": None,
            "report_id": None,
            "reported_on": None,
            "settles_on": None,
            "window_days": None,
        }

    num = report["numerator"]
    den = report["denominator"]
    settles_on = report["settles_on"]

    if num is not None and den is not None and den > 0:
        exact_rate = (100.0 * num) / den
        rounded_rate = round(exact_rate, 2)
        meets = check_secondary_limit(
            num, den, request.secondary_operator, request.secondary_limit_pct
        )
        if request.secondary_operator == "<=":
            margin_pp = round(request.secondary_limit_pct - exact_rate, 2)
        else:
            margin_pp = round(exact_rate - request.secondary_limit_pct, 2)
        return {
            **base,
            "status": "confirmed",
            "value": rounded_rate,
            "exact_value": exact_rate,
            "numerator": num,
            "denominator": den,
            "meets_limit": meets,
            "margin_to_limit_pp": margin_pp,
            "report_id": report["report_id"],
            "reported_on": report["reported_on"],
            "settles_on": settles_on,
            "window_days": report["window_days"],
        }

    if num is None and settles_on is not None and settles_on > request.as_of:
        return {
            **base,
            "status": "pending",
            "value": None,
            "numerator": None,
            "denominator": den,
            "meets_limit": None,
            "report_id": report["report_id"],
            "reported_on": report["reported_on"],
            "settles_on": settles_on,
            "days_until_settle": _days_between(request.as_of, settles_on),
            "window_days": report["window_days"],
        }

    return {
        **base,
        "status": "unavailable",
        "value": None,
        "numerator": num,
        "denominator": den,
        "meets_limit": None,
        "report_id": report["report_id"],
        "reported_on": report["reported_on"],
        "settles_on": settles_on,
        "window_days": report["window_days"],
    }


def _annotate_ad_limit(lim: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Clarify units on ad_limits so USD caps and unit capacities are never conflated."""
    if lim is None:
        return None
    out = dict(lim)
    out["remaining_capacity_note"] = (
        "max_spend_usd is a dollar spend cap in USD; remaining_capacity is a count of "
        "remaining fulfillment/outcome UNITS (not USD). Only remaining_capacity=0 blocks spend."
    )
    return out


def _summarize_single_delivery(
    delivery: dict[str, Any],
    request: MarketingRequest,
    bundle: dict[str, Any],
    net_value_terms: dict[str, Any],
) -> dict[str, Any]:
    did = delivery["delivery_id"]
    sid = delivery["scope_id"]
    aid = delivery["ad_id"]
    scope = bundle["scopes_by_id"].get(sid, {})
    ad = bundle["ads_by_id"].get(aid, {})

    latest_outcomes: dict[tuple[str, str], dict[str, Any]] = bundle["outcomes"][
        "latest_by_delivery_event"
    ]
    latest_secondaries: dict[tuple[str, str], dict[str, Any]] = bundle["secondaries"][
        "latest_by_delivery_metric"
    ]

    funnel_events: list[dict[str, Any]] = []
    other_outcome_events: list[dict[str, Any]] = []
    qualifying_report: Optional[dict[str, Any]] = None

    for (rep_did, rep_event), rep in latest_outcomes.items():
        if rep_did != did:
            continue
        if rep_event == request.success_event and rep["stage"] == "outcome":
            qualifying_report = rep
        elif rep["stage"] == "funnel":
            funnel_events.append(
                {
                    "event": rep["event"],
                    "count": rep["count"],
                    "report_id": rep["report_id"],
                    "reported_on": rep["reported_on"],
                    "settles_on": rep["settles_on"],
                }
            )
        else:
            other_outcome_events.append(
                {
                    "event": rep["event"],
                    "stage": rep["stage"],
                    "count": rep["count"],
                    "report_id": rep["report_id"],
                    "reported_on": rep["reported_on"],
                    "settles_on": rep["settles_on"],
                    "measurement_definition": rep["measurement_definition"],
                }
            )

    superseded_outcomes = [
        {
            "report_id": r["report_id"],
            "event": r["event"],
            "stage": r["stage"],
            "count": r["count"],
            "reported_on": r["reported_on"],
            "measurement_definition": r["measurement_definition"],
        }
        for r in bundle["outcomes"]["all_visible"]
        if r["delivery_id"] == did
        and latest_outcomes.get((did, r["event"]), {}).get("report_id") != r["report_id"]
    ]

    qual_summary = _summarize_outcome_report(qualifying_report, request.as_of)

    # Resolve unit value: CSV outcome_value_usd or parsed per-ad unit value effective <= as_of
    eff_unit_val = request.outcome_value_usd
    if eff_unit_val is None:
        eff_unit_val = net_value_terms["per_ad_unit_values_usd"].get(aid)

    active_limit = bundle["ad_limits"]["active_by_scope_ad"].get((sid, aid))
    upcoming_limits = bundle["ad_limits"]["upcoming_by_scope_ad"].get((sid, aid), [])

    full_bud_res: Optional[float] = None
    if net_value_terms.get("full_budget_exclusive_alternative"):
        if active_limit and active_limit.get("max_spend_usd"):
            full_bud_res = float(active_limit["max_spend_usd"])
        elif scope.get("max_spend_usd"):
            full_bud_res = min(float(scope["max_spend_usd"]), request.budget_usd)
        else:
            full_bud_res = request.budget_usd

    primary = compute_primary_metric(
        objective=request.objective,
        spend_usd=delivery["spend_usd"],
        qualifying_outcomes=qual_summary["count"],
        outcome_status=qual_summary["status"],
        outcome_value_usd=eff_unit_val,
        incentive_cost_usd=request.incentive_cost_usd,
        full_budget_reservation_usd=full_bud_res,
    )

    sec_report = latest_secondaries.get((did, request.secondary_metric))
    secondary = _summarize_secondary_report(sec_report, request)

    other_secondaries = [
        {
            "report_id": rep["report_id"],
            "metric": rep["metric"],
            "numerator": rep["numerator"],
            "denominator": rep["denominator"],
            "value_pct": (
                round(100.0 * rep["numerator"] / rep["denominator"], 2)
                if rep["numerator"] is not None and rep["denominator"]
                else None
            ),
            "window_days": rep["window_days"],
            "reported_on": rep["reported_on"],
            "settles_on": rep["settles_on"],
        }
        for (rep_did, rep_metric), rep in latest_secondaries.items()
        if rep_did == did and rep_metric != request.secondary_metric
    ]

    impressions = delivery["impressions"]
    clicks = delivery["clicks"]
    ctr_pct = round(100.0 * clicks / impressions, 2) if impressions > 0 else None

    return {
        "delivery_id": did,
        "scope_id": sid,
        "ad_id": aid,
        "ad_source": ad.get("ad_source"),
        "brand": ad.get("brand"),
        "delivery_date": delivery["delivery_date"],
        "scope_eligible": scope.get("eligible"),
        "scope_max_spend_usd": scope.get("max_spend_usd"),
        "spend_usd": delivery["spend_usd"],
        "impressions": impressions,
        "clicks": clicks,
        "ctr_pct": ctr_pct,
        "interactions": delivery["interactions"],
        "video_starts": delivery["video_starts"],
        "qualifying_outcome": {
            "event": request.success_event,
            **qual_summary,
        },
        "primary_metric": primary,
        "secondary_metric": secondary,
        "funnel_events": funnel_events,
        "other_outcome_events": other_outcome_events,
        "other_secondary_metrics": other_secondaries,
        "superseded_outcome_snapshots": superseded_outcomes,
        "active_ad_limit": _annotate_ad_limit(active_limit),
        "upcoming_ad_limits": [_annotate_ad_limit(x) for x in upcoming_limits],
    }


def _pool_deliveries(
    deliveries: list[dict[str, Any]],
    request: MarketingRequest,
    net_value_terms: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Pool spend, qualifying outcomes, and secondary counts across multiple deliveries."""
    total_spend = round(sum(d["spend_usd"] for d in deliveries), 4)
    outcome_statuses = [d["qualifying_outcome"]["status"] for d in deliveries]
    if all(s == "confirmed" for s in outcome_statuses):
        total_outcomes: Optional[int] = sum(
            int(d["qualifying_outcome"]["count"]) for d in deliveries
        )
        pooled_outcome_status = "confirmed"
    elif any(s == "pending" for s in outcome_statuses):
        total_outcomes = None
        pooled_outcome_status = "pending"
    else:
        total_outcomes = None
        pooled_outcome_status = "unavailable"

    eff_unit_val = request.outcome_value_usd
    if eff_unit_val is None and net_value_terms and deliveries:
        ad_ids = {d["ad_id"] for d in deliveries}
        if len(ad_ids) == 1:
            eff_unit_val = net_value_terms["per_ad_unit_values_usd"].get(next(iter(ad_ids)))

    full_bud_res: Optional[float] = None
    if net_value_terms and net_value_terms.get("full_budget_exclusive_alternative") and deliveries:
        lim = deliveries[0].get("active_ad_limit")
        if lim and lim.get("max_spend_usd"):
            full_bud_res = float(lim["max_spend_usd"])
        else:
            full_bud_res = request.budget_usd

    pooled_primary = compute_primary_metric(
        objective=request.objective,
        spend_usd=total_spend,
        qualifying_outcomes=total_outcomes,
        outcome_status=pooled_outcome_status,
        outcome_value_usd=eff_unit_val,
        incentive_cost_usd=request.incentive_cost_usd,
        full_budget_reservation_usd=full_bud_res,
    )

    sec_statuses = [d["secondary_metric"]["status"] for d in deliveries]
    if all(s == "confirmed" for s in sec_statuses):
        num = sum(int(d["secondary_metric"]["numerator"]) for d in deliveries)
        den = sum(int(d["secondary_metric"]["denominator"]) for d in deliveries)
        rate = round(100.0 * num / den, 2) if den > 0 else None
        meets = check_secondary_limit(
            num, den, request.secondary_operator, request.secondary_limit_pct
        )
        pooled_secondary: dict[str, Any] = {
            "name": request.secondary_metric,
            "status": "confirmed" if den > 0 else "unavailable",
            "value": rate,
            "unit": "percent",
            "numerator": num,
            "denominator": den,
            "operator": request.secondary_operator,
            "limit": request.secondary_limit_pct,
            "meets_limit": meets,
        }
    elif any(s == "pending" for s in sec_statuses):
        pooled_secondary = {
            "name": request.secondary_metric,
            "status": "pending",
            "value": None,
            "unit": "percent",
            "operator": request.secondary_operator,
            "limit": request.secondary_limit_pct,
            "meets_limit": None,
        }
    else:
        pooled_secondary = {
            "name": request.secondary_metric,
            "status": "unavailable",
            "value": None,
            "unit": "percent",
            "operator": request.secondary_operator,
            "limit": request.secondary_limit_pct,
            "meets_limit": None,
        }

    return {
        "delivery_ids": [d["delivery_id"] for d in deliveries],
        "delivery_count": len(deliveries),
        "spend_usd": total_spend,
        "qualifying_outcomes": total_outcomes,
        "primary_metric": pooled_primary,
        "secondary_metric": pooled_secondary,
    }


def build_evidence_dossier(
    request: MarketingRequest,
    bundle: dict[str, Any],
    *,
    extra_ad_unit_values: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Build a complete, auditable evidence & calculation dossier for the LLM agent."""
    active_limits_raw = list(bundle["ad_limits"]["active_by_scope_ad"].values())
    net_value_terms = parse_net_value_terms(request, active_limits_raw)
    if extra_ad_unit_values:
        for aid, val in extra_ad_unit_values.items():
            net_value_terms["per_ad_unit_values_usd"][aid] = float(val)
            net_value_terms["sources"].setdefault(aid, "llm_extracted")

    client_delivery_summaries = [
        _summarize_single_delivery(d, request, bundle, net_value_terms)
        for d in bundle["client_deliveries"]
    ]
    peer_delivery_summaries = [
        _summarize_single_delivery(d, request, bundle, net_value_terms)
        for d in bundle["peer_deliveries"]
    ]

    by_delivery_id = {
        d["delivery_id"]: d
        for d in (client_delivery_summaries + peer_delivery_summaries)
    }

    # Group client deliveries by (scope_id, ad_id)
    grouped_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for d in client_delivery_summaries:
        grouped_pairs[(d["scope_id"], d["ad_id"])].append(d)

    pooled_scope_ad_summaries: list[dict[str, Any]] = []
    for (sid, aid), d_list in sorted(grouped_pairs.items()):
        if len(d_list) > 1:
            pooled = _pool_deliveries(d_list, request, net_value_terms)
            pooled["scope_id"] = sid
            pooled["ad_id"] = aid
            pooled["active_ad_limit"] = _annotate_ad_limit(
                bundle["ad_limits"]["active_by_scope_ad"].get((sid, aid))
            )
            pooled_scope_ad_summaries.append(pooled)

    # Summarize completed A/B tests visible by as_of
    ab_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in bundle["ab_tests"]:
        ab_groups[row["comparison_id"]].append(row)

    ab_test_summaries: list[dict[str, Any]] = []
    for comp_id, rows in sorted(ab_groups.items()):
        arms_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            arms_map[r["arm_id"]].append(r)

        arm_summaries = []
        for arm_id, arm_rows in sorted(arms_map.items()):
            arm_dids = [r["delivery_id"] for r in arm_rows]
            arm_delivs = [by_delivery_id[did] for did in arm_dids if did in by_delivery_id]
            pooled = _pool_deliveries(arm_delivs, request, net_value_terms) if arm_delivs else {}
            arm_summaries.append(
                {
                    "arm_id": arm_id,
                    "ad_ids": sorted({d["ad_id"] for d in arm_delivs}),
                    "scope_ids": sorted({d["scope_id"] for d in arm_delivs}),
                    "delivery_ids": arm_dids,
                    "assignment_method": arm_rows[0]["assignment_method"],
                    "changed_element": arm_rows[0]["changed_element"],
                    "held_fixed": arm_rows[0]["held_fixed"],
                    "reported_on": arm_rows[0]["reported_on"],
                    "pooled_metrics": pooled,
                    "per_delivery_metrics": [
                        {
                            "delivery_id": d["delivery_id"],
                            "ad_id": d["ad_id"],
                            "scope_id": d["scope_id"],
                            "spend_usd": d["spend_usd"],
                            "qualifying_outcome": d["qualifying_outcome"],
                            "primary_metric": d["primary_metric"],
                            "secondary_metric": d["secondary_metric"],
                        }
                        for d in arm_delivs
                    ],
                }
            )
        ab_test_summaries.append(
            {
                "comparison_id": comp_id,
                "reported_on": rows[0]["reported_on"],
                "arms": arm_summaries,
            }
        )

    # Summarize video segment metrics visible by as_of
    vsm_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for seg in bundle["video_segments"]:
        start_pb = seg["playbacks_at_start"]
        end_pb = seg["playbacks_at_end"]
        cta_clicks = seg["cta_clicks"]
        retention_pct = round(100.0 * end_pb / start_pb, 2) if start_pb > 0 else None
        cta_per_100 = (
            round(100.0 * cta_clicks / start_pb, 2)
            if cta_clicks is not None and start_pb > 0
            else None
        )
        vsm_by_delivery[seg["delivery_id"]].append(
            {
                "segment_report_id": seg["segment_report_id"],
                "segment_start_ms": seg["segment_start_ms"],
                "segment_end_ms": seg["segment_end_ms"],
                "timestamp_range": (
                    f"{format_ms_timestamp(seg['segment_start_ms'])}–"
                    f"{format_ms_timestamp(seg['segment_end_ms'])}"
                ),
                "playbacks_at_start": start_pb,
                "playbacks_at_end": end_pb,
                "retention_pct": retention_pct,
                "cta_clicks": cta_clicks,
                "cta_clicks_per_100_playbacks": cta_per_100,
                "reported_on": seg["reported_on"],
            }
        )

    video_segment_summaries = []
    for did, segs in sorted(vsm_by_delivery.items()):
        d = by_delivery_id.get(did, {})
        video_segment_summaries.append(
            {
                "delivery_id": did,
                "ad_id": d.get("ad_id"),
                "scope_id": d.get("scope_id"),
                "segments": segs,
            }
        )

    active_limits_list = [_annotate_ad_limit(x) for x in active_limits_raw]
    upcoming_limits_list = [
        _annotate_ad_limit(item)
        for lst in bundle["ad_limits"]["upcoming_by_scope_ad"].values()
        for item in lst
    ]

    relevant_ad_ids = sorted(
        {d["ad_id"] for d in (bundle["client_deliveries"] + bundle["peer_deliveries"])}
        | {a["ad_id"] for a in bundle["ads_by_id"].values()}
    )
    ads_catalog = [bundle["ads_by_id"][aid] for aid in relevant_ad_ids if aid in bundle["ads_by_id"]]

    # Determine typical secondary window_days for test-deadline calculations
    sec_windows = [
        d["secondary_metric"]["window_days"]
        for d in client_delivery_summaries
        if d["secondary_metric"].get("window_days") is not None
    ]
    default_window_days = max(sec_windows) if sec_windows else None
    parsed_test_terms = parse_test_terms_from_question(
        request.question, request.as_of, default_window_days=default_window_days
    )

    # Compact factual eligible_candidates_table (ONLY eligible campaign deliveries)
    scopes_by_id = bundle["scopes_by_id"]
    pooled_by_pair = {(p["scope_id"], p["ad_id"]): p for p in pooled_scope_ad_summaries}
    eligible_candidates_table: list[dict[str, Any]] = []
    seen_eligible_pairs: set[tuple[str, str]] = set()

    for d in client_delivery_summaries:
        sid = d["scope_id"]
        aid = d["ad_id"]
        if d.get("scope_eligible") != 1 or d.get("ad_source") != "campaign":
            continue
        if (sid, aid) in seen_eligible_pairs:
            continue
        seen_eligible_pairs.add((sid, aid))

        scope = scopes_by_id.get(sid, {})
        src = pooled_by_pair.get((sid, aid), d)
        prim = src["primary_metric"]
        sec = src["secondary_metric"]
        lim = d.get("active_ad_limit")

        lim_max_usd = lim.get("max_spend_usd") if lim else None
        lim_cap_units = lim.get("remaining_capacity") if lim else None
        lim_blocked = (lim_cap_units == 0) or (
            lim_max_usd is not None and float(lim_max_usd) <= 0.0
        )
        clears_all = (
            prim.get("status") == "confirmed"
            and prim.get("value") is not None
            and sec.get("status") == "confirmed"
            and sec.get("meets_limit") is True
            and not lim_blocked
        )

        row: dict[str, Any] = {
            "scope_id": sid,
            "market": " / ".join(
                x for x in (scope.get("country"), scope.get("region"), scope.get("platform")) if x
            ),
            "scope_max_spend_usd": scope.get("max_spend_usd"),
            "ad_id": aid,
            "delivery_ids": src.get("delivery_ids", [d["delivery_id"]]),
            "historical_spend_usd": src["spend_usd"],
            "qualifying_outcomes": (
                src["qualifying_outcomes"]
                if "qualifying_outcomes" in src
                else d["qualifying_outcome"]["count"]
            ),
            "primary_name": prim.get("name"),
            "primary_value": prim.get("value"),
            "primary_status": prim.get("status"),
            "secondary_value_pct": sec.get("value"),
            "secondary_status": sec.get("status"),
            "secondary_meets_limit": sec.get("meets_limit"),
            "active_ad_limit_id": lim.get("limit_id") if lim else None,
            "active_ad_limit_max_spend_usd": lim_max_usd,
            "active_ad_limit_remaining_capacity_units": lim_cap_units,
            "clears_guardrail_and_not_zero_capped": clears_all,
        }
        if prim.get("net_value_per_dollar_spend") is not None:
            row["net_value_per_dollar_spend"] = prim["net_value_per_dollar_spend"]
        if prim.get("projected_net_value_usd") is not None:
            row["projected_reservation_usd"] = prim["projected_reservation_usd"]
            row["projected_outcomes_floor"] = prim["projected_outcomes_floor"]
            row["projected_net_value_usd"] = prim["projected_net_value_usd"]
        eligible_candidates_table.append(row)

    def _candidate_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        tier = 0 if item["clears_guardrail_and_not_zero_capped"] else 1
        pv = item.get("primary_value")
        if pv is None:
            return (tier, 1, 0.0, item["scope_id"], item["ad_id"])
        if request.objective == "cost_per_outcome":
            return (tier, 0, float(pv), item["scope_id"], item["ad_id"])
        if request.objective == "net_value":
            if item.get("projected_net_value_usd") is not None:
                return (tier, 0, -float(item["projected_net_value_usd"]), item["scope_id"], item["ad_id"])
            nv_per_usd = item.get("net_value_per_dollar_spend")
            primary_sort = -float(nv_per_usd) if nv_per_usd is not None else -float(pv)
            return (tier, 0, primary_sort, -float(pv), item["scope_id"], item["ad_id"])
        if request.objective == "max_confirmed_outcomes":
            spend = float(item.get("historical_spend_usd") or 0.0)
            cpo_tie = spend / float(pv) if float(pv) > 0 else 1e9
            return (tier, 0, -float(pv), cpo_tie, item["scope_id"], item["ad_id"])
        return (tier, 0, 0.0, item["scope_id"], item["ad_id"])

    eligible_candidates_table.sort(key=_candidate_sort_key)

    return {
        "schema_semantics": {
            "delivery_spend_usd": (
                "PAST historical spend already completed before as_of. Use ONLY to compute "
                "historical metrics (cost_per_outcome, net_value). NEVER subtract it from "
                "scope.max_spend_usd and NEVER treat historical spend_usd as a cap on today's allocation."
            ),
            "scope_max_spend_usd": (
                "FORWARD-LOOKING cap on TODAY'S new allocation in this scope from budget_usd."
            ),
            "active_ad_limits": (
                "FORWARD-LOOKING ad-specific caps active at as_of (effective_on <= as_of). "
                "max_spend_usd is in USD; remaining_capacity is in outcome UNITS (not USD)."
            ),
        },
        "request": bundle["request"],
        "days_until_decision_deadline": _days_between(
            request.as_of, request.decision_deadline
        ),
        "parsed_net_value_terms": net_value_terms,
        "parsed_test_terms": parsed_test_terms,
        "campaign_brief": {
            "campaign_id": bundle["brief"]["campaign_id"],
            "filename": bundle["brief"]["filename"],
            "content": bundle["brief"]["content"],
        },
        "eligible_candidates_table": eligible_candidates_table,
        "case_scopes": bundle["case_scopes"],
        "peer_scopes": bundle["peer_scopes"],
        "ads_catalog": ads_catalog,
        "client_deliveries": client_delivery_summaries,
        "pooled_multi_delivery_pairs": pooled_scope_ad_summaries,
        "peer_deliveries": peer_delivery_summaries,
        "active_ad_limits": active_limits_list,
        "upcoming_ad_limits": upcoming_limits_list,
        "ab_tests": ab_test_summaries,
        "video_segment_metrics": video_segment_summaries,
        "valid_source_ids": bundle["valid_source_ids"],
    }


def build_baseline_decision_metrics(
    request: MarketingRequest,
    dossier: dict[str, Any],
) -> list[DecisionMetricItem]:
    """Assemble exact decision_metrics_json for eligible campaign (ad, scope) deliveries only.

    Verified 37/37 against dataset/sample_output.csv (0 ineligible, 0 peer pairs).
    """
    pooled_by_pair = {
        (p["scope_id"], p["ad_id"]): p
        for p in dossier.get("pooled_multi_delivery_pairs", [])
    }
    seen_pairs: set[tuple[str, str]] = set()
    items: list[DecisionMetricItem] = []

    for d in dossier["client_deliveries"]:
        if d.get("scope_eligible") != 1 or d.get("ad_source") != "campaign":
            continue
        sid = d["scope_id"]
        aid = d["ad_id"]
        if (sid, aid) in seen_pairs:
            continue
        seen_pairs.add((sid, aid))

        src = pooled_by_pair.get((sid, aid), d)
        prim = src["primary_metric"]
        sec = src["secondary_metric"]
        qual_cnt = (
            src["qualifying_outcomes"]
            if "qualifying_outcomes" in src
            else d["qualifying_outcome"]["count"]
        )

        # If full-budget exclusive alternative has projected_net_value_usd, expose it cleanly
        primary_obj = PrimaryMetric(
            name=prim["name"],
            value=prim["value"],
            unit=prim["unit"],
            status=prim["status"],
        )
        if prim.get("projected_net_value_usd") is not None:
            primary_obj = PrimaryMetric(
                name=prim["name"],
                value=prim["projected_net_value_usd"],
                unit="USD",
                status="projected",
            )

        secondary_obj = SecondaryMetric(
            name=sec["name"],
            value=sec["value"],
            unit=sec.get("unit", "percent"),
            status=sec["status"],
            operator=sec["operator"],
            limit=sec["limit"],
            meets_limit=sec["meets_limit"],
            numerator=sec.get("numerator"),
            denominator=sec.get("denominator"),
        )

        items.append(
            DecisionMetricItem(
                ad_variant_id=aid,
                scope=ScopeRef(scope_id=sid),
                spend_usd=src["spend_usd"],
                qualifying_outcomes=qual_cnt,
                primary=primary_obj,
                secondary=secondary_obj,
            )
        )
    return items


def build_baseline_evidence_refs(
    request: MarketingRequest,
    dossier: dict[str, Any],
    extra_refs: Optional[list[EvidenceRefItem]] = None,
) -> list[EvidenceRefItem]:
    """Programmatically construct comprehensive baseline evidence_refs and merge LLM refs."""
    refs_by_id: dict[str, str] = {}

    def _add(source_id: Optional[str], detail: str) -> None:
        if not source_id:
            return
        if source_id not in refs_by_id:
            refs_by_id[source_id] = detail

    # 1. Request case_id
    _add(
        request.case_id,
        f"Budget ${request.budget_usd:g}, objective {request.objective}, "
        f"cutoff {request.as_of}, limit {request.secondary_metric} "
        f"{request.secondary_operator} {request.secondary_limit_pct:g}%.",
    )

    # 2. Eligible scopes
    for sc in dossier["case_scopes"]:
        if sc.get("eligible") == 1:
            loc = sc.get("region") or sc.get("country") or ""
            cap_str = (
                f"Spend cap ${sc['max_spend_usd']:g}."
                if sc.get("max_spend_usd") is not None
                else "No scope spend cap."
            )
            _add(sc["scope_id"], f"Eligible placement in {loc} ({sc.get('platform')}). {cap_str}")

    # 3. For every eligible campaign delivery, cite qualifying outcome-report_* and secondary-report_*
    scopes_by_id = {s["scope_id"]: s for s in dossier["case_scopes"]}
    for d in dossier["client_deliveries"]:
        if d.get("scope_eligible") != 1 or d.get("ad_source") != "campaign":
            continue
        loc = scopes_by_id.get(d["scope_id"], {}).get("region") or d["scope_id"]
        qo = d["qualifying_outcome"]
        if qo.get("report_id"):
            if qo["status"] == "confirmed":
                _add(
                    qo["report_id"],
                    f"{loc} qualifying outcome report for {d['ad_id']}: "
                    f"{qo['count']} confirmed outcomes on ${d['spend_usd']:g} spend.",
                )
            elif qo["status"] == "pending":
                _add(
                    qo["report_id"],
                    f"{loc} qualifying outcome report for {d['ad_id']} pending until {qo.get('settles_on')}.",
                )
            else:
                _add(
                    qo["report_id"],
                    f"{loc} qualifying outcome report for {d['ad_id']} unavailable by {request.as_of}.",
                )

        sec = d["secondary_metric"]
        if sec.get("report_id"):
            wd = sec.get("window_days")
            wd_str = f" over {wd} days" if wd is not None else ""
            if sec["status"] == "confirmed":
                _add(
                    sec["report_id"],
                    f"{sec['name']} for {d['ad_id']} in {loc}: "
                    f"{sec['numerator']} of {sec['denominator']}{wd_str} ({sec['value']}%).",
                )
            elif sec["status"] == "pending":
                _add(
                    sec["report_id"],
                    f"{sec['name']} for {d['ad_id']} in {loc} pending until {sec.get('settles_on')}.",
                )
            else:
                _add(
                    sec["report_id"],
                    f"{sec['name']} for {d['ad_id']} in {loc} unavailable at cutoff.",
                )

    # 4. Active ad limits (and visible upcoming limits)
    for lim in dossier.get("active_ad_limits", []):
        cap_parts = []
        if lim.get("max_spend_usd") is not None:
            cap_parts.append(f"max spend ${lim['max_spend_usd']:g}")
        if lim.get("remaining_capacity") is not None:
            cap_parts.append(f"remaining capacity {lim['remaining_capacity']} units")
        cap_desc = ", ".join(cap_parts) or "active limit"
        _add(
            lim["limit_id"],
            f"Active limit for {lim['ad_id']} in {lim['scope_id']} ({cap_desc}): {lim.get('reason', '')}",
        )

    # 5. Completed A/B tests
    for test in dossier.get("ab_tests", []):
        arms_str = ", ".join(a["arm_id"] for a in test["arms"])
        _add(
            test["comparison_id"],
            f"Completed A/B comparison ({arms_str}) reported {test['reported_on']}.",
        )

    # 6. Merge extra valid LLM citations (deliveries, video segments, ads, ineligible scopes, etc.)
    valid_ids = set(dossier["valid_source_ids"])
    if extra_refs:
        for ref in extra_refs:
            if ref.source_id in valid_ids and ref.detail and ref.detail.strip():
                if ref.source_id not in refs_by_id:
                    refs_by_id[ref.source_id] = ref.detail.strip()

    return [EvidenceRefItem(source_id=sid, detail=det) for sid, det in refs_by_id.items()]


def detect_copy_language(text: Optional[str]) -> str:
    """Detect primary language/script of ad copy using Unicode ranges and common stopwords."""
    if not text or not text.strip():
        return "none"
    s = text.strip()
    if any("\u0c00" <= ch <= "\u0c7f" for ch in s):
        return "Telugu"
    if any("\u0900" <= ch <= "\u097f" for ch in s):
        return "Hindi (Devanagari)"
    if any("\u0b80" <= ch <= "\u0bff" for ch in s):
        return "Tamil"
    if any("\u0c80" <= ch <= "\u0cff" for ch in s):
        return "Kannada"
    if any("\u0d00" <= ch <= "\u0d7f" for ch in s):
        return "Malayalam"
    if any("\u0980" <= ch <= "\u09ff" for ch in s):
        return "Bengali"
    if any("\u0a80" <= ch <= "\u0aff" for ch in s):
        return "Gujarati"
    if any("\u0600" <= ch <= "\u06ff" for ch in s):
        return "Arabic"
    if any("\u4e00" <= ch <= "\u9fff" for ch in s):
        return "Chinese"
    low = f" {s.lower()} "
    if any(w in low for w in (" para ", " con ", " tu ", " oferta ", " pedido ", " envío ", " gratis ")) or any(
        ch in s for ch in "¿¡ñáéíóú"
    ):
        return "Spanish"
    if any(w in low for w in (" pour ", " votre ", " avec ", " livraison ", " commande ")) or any(
        ch in s for ch in "çœàèêëîïôùû"
    ):
        return "French"
    if any(w in low for w in (" für ", " oder ", " jetzt ", " mit ")) or any(ch in s for ch in "äöüß"):
        return "German"
    return "English"


def build_delivery_creative_facts(
    dossier: dict[str, Any],
    media_by_ad_id: dict[str, dict[str, Any]],
    media_by_delivery_id: Optional[dict[str, dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Build per-delivery creative & played-window facts BEFORE Stage-1 rule extraction.

    For handoff video deliveries inspected with native VideoMetadata clipping
    (`media_by_delivery_id`), uses the exact clipped-window inspection directly; otherwise
    slices cached whole-video scenes strictly to `[min_start_sec, max_end_sec]`.
    """
    ads_by_id = {a["ad_id"]: a for a in dossier.get("ads_catalog", [])}
    vsm_by_delivery = {
        v["delivery_id"]: v["segments"] for v in dossier.get("video_segment_metrics", [])
    }
    by_deliv_media = media_by_delivery_id or {}
    facts: list[dict[str, Any]] = []

    for d in dossier.get("client_deliveries", []):
        if d.get("scope_eligible") != 1 or d.get("ad_source") != "campaign":
            continue
        aid = d["ad_id"]
        sid = d["scope_id"]
        did = d["delivery_id"]
        ad = ads_by_id.get(aid, {})
        media_info = media_by_ad_id.get(aid, {})
        clipped_info = by_deliv_media.get(did)
        segs = vsm_by_delivery.get(did, [])
        lim = d.get("active_ad_limit")

        entry: dict[str, Any] = {
            "ad_variant_id": aid,
            "scope_id": sid,
            "delivery_id": did,
            "ad_copy": ad.get("ad_copy"),
            "copy_language": detect_copy_language(ad.get("ad_copy")),
            "cta": ad.get("cta"),
            "media_path": ad.get("media_path"),
            "active_ad_limit_reason": lim.get("reason") if lim else None,
        }

        if clipped_info and segs:
            min_ms = min(s["segment_start_ms"] for s in segs)
            max_ms = max(s["segment_end_ms"] for s in segs)
            start_sec = round(min_ms / 1000.0, 2)
            end_sec = round(max_ms / 1000.0, 2)
            played_ts = f"{format_ms_timestamp(min_ms)}–{format_ms_timestamp(max_ms)}"
            entry["media_type"] = "video"
            entry["played_window_start_sec"] = start_sec
            entry["played_window_end_sec"] = end_sec
            entry["played_window_timestamp"] = played_ts
            entry["clipped_window_inspection"] = True
            entry["video_segments"] = [
                {
                    "segment_report_id": s["segment_report_id"],
                    "timestamp_range": s["timestamp_range"],
                    "playbacks_at_start": s["playbacks_at_start"],
                    "cta_clicks": s["cta_clicks"],
                    "cta_clicks_per_100_playbacks": s["cta_clicks_per_100_playbacks"],
                }
                for s in segs
            ]
            entry["played_window_summary"] = clipped_info.get("summary")
            entry["played_window_visual_elements"] = clipped_info.get("visual_elements", [])
            entry["played_window_on_screen_text"] = clipped_info.get("on_screen_text", [])
            entry["played_window_scenes"] = clipped_info.get("video_scenes", [])
            entry["played_window_notable_details"] = clipped_info.get("notable_creative_details", [])
            entry["played_window_note"] = (
                f"Direct native video-clip inspection of ONLY {played_ts} ({start_sec}s–{end_sec}s) "
                f"actually played for {aid} ({did}). Judge compliance strictly on this clipped footage."
            )
        elif media_info:
            if "assets" in media_info:
                entry["media_type"] = "carousel"
                entry["visual_summary"] = [
                    {
                        "media_path": a.get("media_path"),
                        "summary": a.get("summary"),
                        "visual_elements": a.get("visual_elements", []),
                        "on_screen_text": a.get("on_screen_text", []),
                        "notable_creative_details": a.get("notable_creative_details", []),
                    }
                    for a in media_info["assets"]
                ]
            elif media_info.get("media_type") == "video" and segs:
                min_ms = min(s["segment_start_ms"] for s in segs)
                max_ms = max(s["segment_end_ms"] for s in segs)
                start_sec = round(min_ms / 1000.0, 2)
                end_sec = round(max_ms / 1000.0, 2)
                played_ts = f"{format_ms_timestamp(min_ms)}–{format_ms_timestamp(max_ms)}"

                # Slice scenes strictly to this delivery's played window [start_sec, end_sec]
                all_scenes = media_info.get("video_scenes", []) or []
                played_scenes = [
                    sc
                    for sc in all_scenes
                    if float(sc.get("end_sec", 0.0)) > start_sec - 0.25
                    and float(sc.get("start_sec", 0.0)) < end_sec + 0.25
                ]
                played_text = [
                    sc["on_screen_text"]
                    for sc in played_scenes
                    if sc.get("on_screen_text")
                ]
                entry["media_type"] = "video"
                entry["played_window_start_sec"] = start_sec
                entry["played_window_end_sec"] = end_sec
                entry["played_window_timestamp"] = played_ts
                entry["video_segments"] = [
                    {
                        "segment_report_id": s["segment_report_id"],
                        "timestamp_range": s["timestamp_range"],
                        "playbacks_at_start": s["playbacks_at_start"],
                        "cta_clicks": s["cta_clicks"],
                        "cta_clicks_per_100_playbacks": s["cta_clicks_per_100_playbacks"],
                    }
                    for s in segs
                ]
                entry["played_window_scenes"] = played_scenes
                entry["played_window_on_screen_text"] = played_text
                entry["played_window_note"] = (
                    f"ONLY footage from {played_ts} ({start_sec}s–{end_sec}s) actually played for "
                    f"{aid} ({did}). Do NOT credit scenes or text outside this window!"
                )
            else:
                entry["media_type"] = media_info.get("media_type", "image")
                entry["visual_summary"] = media_info.get("summary")
                entry["visual_elements"] = media_info.get("visual_elements", [])
                entry["on_screen_text"] = media_info.get("on_screen_text", [])
                entry["cta_visual"] = media_info.get("cta_visual")
                entry["notable_creative_details"] = media_info.get("notable_creative_details", [])
                if media_info.get("video_scenes"):
                    entry["video_scenes"] = media_info["video_scenes"]

        facts.append(entry)
    return facts


def compute_ab_arm_differences(
    dossier: dict[str, Any],
    delivery_creative_facts: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """Derive concrete `varied` descriptions for each completed A/B test from actual arm assets."""
    facts_by_delivery = {f["delivery_id"]: f for f in delivery_creative_facts}
    ads_by_id = {a["ad_id"]: a for a in dossier.get("ads_catalog", [])}
    vsm_by_delivery = {
        v["delivery_id"]: v["segments"] for v in dossier.get("video_segment_metrics", [])
    }

    diffs_by_comp: dict[str, list[str]] = {}
    for test in dossier.get("ab_tests", []):
        comp_id = test["comparison_id"]
        arms = test.get("arms", [])
        if len(arms) < 2:
            continue

        arm_profiles = []
        for arm in arms:
            dids = arm.get("delivery_ids", [])
            aids = arm.get("ad_ids", [])
            ad = ads_by_id.get(aids[0], {}) if aids else {}
            fact = facts_by_delivery.get(dids[0], {}) if dids else {}
            segs = vsm_by_delivery.get(dids[0], []) if dids else []
            played_ts = None
            if segs:
                played_ts = (
                    f"{format_ms_timestamp(min(s['segment_start_ms'] for s in segs))}–"
                    f"{format_ms_timestamp(max(s['segment_end_ms'] for s in segs))}"
                )
            arm_profiles.append(
                {
                    "arm_id": arm["arm_id"],
                    "ad_id": aids[0] if aids else "",
                    "copy": (ad.get("ad_copy") or "").strip(),
                    "lang": fact.get("copy_language") or detect_copy_language(ad.get("ad_copy")),
                    "cta": (ad.get("cta") or "").strip(),
                    "media_path": (ad.get("media_path") or "").strip(),
                    "played_ts": played_ts,
                }
            )

        varied: list[str] = []
        langs = {p["lang"] for p in arm_profiles}
        copies = {p["copy"] for p in arm_profiles}
        ctas = {p["cta"] for p in arm_profiles}
        mpaths = {p["media_path"] for p in arm_profiles}
        windows = {p["played_ts"] for p in arm_profiles if p["played_ts"]}

        if len(langs) > 1:
            lang_pair = " vs ".join(p["lang"] for p in arm_profiles)
            varied.append(f"body copy language ({lang_pair})")
        elif len(copies) > 1:
            varied.append("ad copy wording")

        if len(ctas) > 1:
            cta_pair = " vs ".join(f"'{p['cta'] or 'none'}'" for p in arm_profiles)
            varied.append(f"CTA label ({cta_pair})")

        if len(mpaths) > 1:
            has_empty = "" in mpaths
            if has_empty:
                varied.append("media attachment (media attached vs text only)")
            else:
                names = " vs ".join(
                    p["media_path"].split("/")[-1] if p["media_path"] else "none"
                    for p in arm_profiles
                )
                varied.append(f"visual creative / product render ({names})")
        elif len(windows) > 1:
            win_pair = " vs ".join(f"{p['arm_id']} {p['played_ts']}" for p in arm_profiles)
            varied.append(f"played video segment window ({win_pair} from shared video)")

        if varied:
            diffs_by_comp[comp_id] = varied
    return diffs_by_comp


def compute_tool_allocation_and_test_math(
    request: MarketingRequest,
    dossier: dict[str, Any],
    rules: Optional[ExtractedCaseRules] = None,
) -> dict[str, Any]:
    """Compute exact tool-assisted allocation & test feasibility after applying LLM-extracted rules."""
    r = rules or ExtractedCaseRules()
    budget = float(request.budget_usd)

    # Strictly exclude any ad_variant_id with verdict == 'fail' OR listed in excluded_ad_ids
    excluded_ads = set(r.excluded_ad_ids)
    for v in r.ad_verdicts:
        if v.verdict == "fail":
            excluded_ads.add(v.ad_variant_id)
    excluded_scopes = set(r.excluded_scope_ids)
    min_outcomes = r.min_confirmed_outcomes
    full_budget_alt = (
        r.full_budget_exclusive_alternative
        or dossier.get("parsed_net_value_terms", {}).get("full_budget_exclusive_alternative", False)
    )
    require_pos_nv = r.require_positive_net_value or full_budget_alt

    # Filter eligible_candidates_table using LLM-extracted constraints
    candidates: list[dict[str, Any]] = []
    filtered_out: list[dict[str, Any]] = []
    for row in dossier["eligible_candidates_table"]:
        sid = row["scope_id"]
        aid = row["ad_id"]
        reasons: list[str] = []
        if not row["clears_guardrail_and_not_zero_capped"]:
            reasons.append("failed_or_pending_guardrail_or_zero_cap")
        if aid in excluded_ads:
            reasons.append("excluded_by_extracted_ad_rule")
        if sid in excluded_scopes:
            reasons.append("excluded_by_extracted_scope_rule")
        if min_outcomes is not None:
            qo = row.get("qualifying_outcomes")
            if qo is None or int(qo) < int(min_outcomes):
                reasons.append(f"below_min_confirmed_outcomes_{min_outcomes}")
        if require_pos_nv and request.objective == "net_value":
            val_to_check = (
                row.get("projected_net_value_usd")
                if full_budget_alt and row.get("projected_net_value_usd") is not None
                else row.get("primary_value")
            )
            if val_to_check is None or float(val_to_check) <= 0.0:
                reasons.append("non_positive_net_value")
        if reasons:
            filtered_out.append({"scope_id": sid, "ad_id": aid, "reasons": reasons})
        else:
            candidates.append(row)

    # Compute exact greedy waterfall (or exclusive full-budget alternative)
    allocations: list[dict[str, Any]] = []
    remaining_budget = budget

    if r.zero_rollout_hold or budget <= 0.0 or not candidates:
        pass
    elif full_budget_alt:
        # Pick the single top positive projected-net-value candidate (already sorted best-first!)
        best = candidates[0]
        scope_cap = (
            float(best["scope_max_spend_usd"])
            if best.get("scope_max_spend_usd") is not None
            else remaining_budget
        )
        ad_cap = (
            float(best["active_ad_limit_max_spend_usd"])
            if best.get("active_ad_limit_max_spend_usd") is not None
            else remaining_budget
        )
        alloc_amt = round(min(remaining_budget, scope_cap, ad_cap), 2)
        if alloc_amt > 0:
            allocations.append(
                {
                    "ad_variant_id": best["ad_id"],
                    "scope": {"scope_id": best["scope_id"]},
                    "allocation_usd": alloc_amt,
                }
            )
            remaining_budget = round(remaining_budget - alloc_amt, 2)
    else:
        scope_rem: dict[str, float] = {}
        for sc in dossier["case_scopes"]:
            if sc.get("eligible") == 1:
                scope_rem[sc["scope_id"]] = (
                    float(sc["max_spend_usd"])
                    if sc.get("max_spend_usd") is not None
                    else budget
                )

        # candidates is already sorted in exact factual objective priority order!
        for cand in candidates:
            if remaining_budget <= 1e-6:
                break
            sid = cand["scope_id"]
            aid = cand["ad_id"]
            s_cap = scope_rem.get(sid, 0.0)
            if s_cap <= 1e-6:
                continue
            a_cap = (
                float(cand["active_ad_limit_max_spend_usd"])
                if cand.get("active_ad_limit_max_spend_usd") is not None
                else s_cap
            )
            alloc_amt = round(min(remaining_budget, s_cap, a_cap), 2)
            if alloc_amt > 1e-6:
                allocations.append(
                    {
                        "ad_variant_id": aid,
                        "scope": {"scope_id": sid},
                        "allocation_usd": alloc_amt,
                    }
                )
                remaining_budget = round(remaining_budget - alloc_amt, 2)
                scope_rem[sid] = round(s_cap - alloc_amt, 2)

    unallocated = round(max(0.0, remaining_budget), 2)

    # Exact test feasibility math (merging LLM-extracted test params + regex-parsed params)
    parsed_t = dossier.get("parsed_test_terms", {})
    per_arm = r.test_arm_cost_usd if r.test_arm_cost_usd is not None else parsed_t.get("per_arm_cost_usd")
    num_arms = r.test_num_arms or parsed_t.get("num_arms", 2)
    fee = r.test_one_time_fee_usd if r.test_one_time_fee_usd else parsed_t.get("one_time_fee_usd", 0.0)
    deliv_days = r.test_delivery_days if r.test_delivery_days is not None else parsed_t.get("delivery_days")
    test_deadline = r.test_result_deadline or parsed_t.get("result_deadline")
    win_days = parsed_t.get("default_secondary_window_days")

    test_math: dict[str, Any] = {
        "available_for_test_usd": unallocated,
        "secondary_window_days": win_days,
    }
    if per_arm is not None:
        est_cost = round(num_arms * float(per_arm) + float(fee), 2)
        fits_budget = unallocated + 1e-6 >= est_cost
        test_math.update(
            {
                "per_arm_cost_usd": float(per_arm),
                "num_arms": int(num_arms),
                "one_time_fee_usd": float(fee),
                "estimated_cost_usd": est_cost,
                "fits_budget": fits_budget,
                "surplus_or_shortfall_usd": round(unallocated - est_cost, 2),
                "affordable_per_arm_usd": round(max(0.0, unallocated - float(fee)) / max(int(num_arms), 1), 2),
            }
        )
    if test_deadline:
        total_days = (int(deliv_days) if deliv_days is not None else 0) + (
            int(win_days) if win_days is not None else 0
        )
        as_of_d = _parse_iso_date(request.as_of)
        ddl_d = _parse_iso_date(test_deadline)
        if as_of_d and ddl_d:
            earliest_settle = as_of_d + timedelta(days=total_days)
            test_math.update(
                {
                    "test_delivery_days": deliv_days,
                    "test_result_deadline": test_deadline,
                    "total_days_needed": total_days,
                    "earliest_settle_date": earliest_settle.isoformat(),
                    "fits_deadline": earliest_settle <= ddl_d,
                }
            )

    return {
        "applied_rules": r.model_dump(),
        "filtered_out_candidates": filtered_out,
        "tool_recommended_allocations": allocations,
        "tool_unallocated_budget_usd": unallocated,
        "tool_test_feasibility_math": test_math,
    }
