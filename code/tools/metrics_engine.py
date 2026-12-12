"""Evidence & calculation tool (strictly non-decisional) for campaign performance data.

Computes clean base metrics, active/upcoming caps, A/B arm aggregations, video segment
CTA rates, and peer benchmark summaries using only records visible on or before `as_of`.
Does NOT make allocation decisions or override hidden constraints stated in `question`.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Optional

from tools.data_store import MarketingRequest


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


def compute_primary_metric(
    objective: str,
    spend_usd: float,
    qualifying_outcomes: Optional[int],
    outcome_status: str,
    outcome_value_usd: Optional[float],
    incentive_cost_usd: Optional[float],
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
                    "outcome_value_usd is null in the request CSV. Check the question text "
                    "and campaign brief for ad-specific or campaign unit values/incentives."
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
        # Positive cushion = passes with room; negative = fails by that margin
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

    # Collect all funnel & outcome reports for this delivery (latest snapshot per event)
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

    # Also capture any prior superseded outcome snapshots visible by as_of for auditability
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
    primary = compute_primary_metric(
        objective=request.objective,
        spend_usd=delivery["spend_usd"],
        qualifying_outcomes=qual_summary["count"],
        outcome_status=qual_summary["status"],
        outcome_value_usd=request.outcome_value_usd,
        incentive_cost_usd=request.incentive_cost_usd,
    )

    sec_report = latest_secondaries.get((did, request.secondary_metric))
    secondary = _summarize_secondary_report(sec_report, request)

    # Include any other secondary metrics reported for this delivery (for peer or extra context)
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

    active_limit = bundle["ad_limits"]["active_by_scope_ad"].get((sid, aid))
    upcoming_limits = bundle["ad_limits"]["upcoming_by_scope_ad"].get((sid, aid), [])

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

    pooled_primary = compute_primary_metric(
        objective=request.objective,
        spend_usd=total_spend,
        qualifying_outcomes=total_outcomes,
        outcome_status=pooled_outcome_status,
        outcome_value_usd=request.outcome_value_usd,
        incentive_cost_usd=request.incentive_cost_usd,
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
) -> dict[str, Any]:
    """Build a complete, non-decisional evidence & calculation dossier for the LLM agent."""
    client_delivery_summaries = [
        _summarize_single_delivery(d, request, bundle)
        for d in bundle["client_deliveries"]
    ]
    peer_delivery_summaries = [
        _summarize_single_delivery(d, request, bundle)
        for d in bundle["peer_deliveries"]
    ]

    by_delivery_id = {
        d["delivery_id"]: d
        for d in (client_delivery_summaries + peer_delivery_summaries)
    }

    # Group client deliveries by (scope_id, ad_id) so multi-delivery pairs have pooled stats too
    grouped_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for d in client_delivery_summaries:
        grouped_pairs[(d["scope_id"], d["ad_id"])].append(d)

    pooled_scope_ad_summaries: list[dict[str, Any]] = []
    for (sid, aid), d_list in sorted(grouped_pairs.items()):
        if len(d_list) > 1:
            pooled = _pool_deliveries(d_list, request)
            pooled["scope_id"] = sid
            pooled["ad_id"] = aid
            pooled["active_ad_limit"] = bundle["ad_limits"]["active_by_scope_ad"].get(
                (sid, aid)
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
            pooled = _pool_deliveries(arm_delivs, request) if arm_delivs else {}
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

    # Collect ad-limits summary (including any active/upcoming limit on scopes even if no delivery)
    active_limits_list = [
        _annotate_ad_limit(x) for x in bundle["ad_limits"]["active_by_scope_ad"].values()
    ]
    upcoming_limits_list = [
        _annotate_ad_limit(item)
        for lst in bundle["ad_limits"]["upcoming_by_scope_ad"].values()
        for item in lst
    ]

    # Collect unique media paths relevant to this case
    relevant_ad_ids = sorted(
        {d["ad_id"] for d in (bundle["client_deliveries"] + bundle["peer_deliveries"])}
        | {a["ad_id"] for a in bundle["ads_by_id"].values()}
    )
    ads_catalog = [bundle["ads_by_id"][aid] for aid in relevant_ad_ids if aid in bundle["ads_by_id"]]

    # Build a compact, strictly factual read-only table of eligible campaign candidates
    # sorted by objective efficiency so the LLM can scan all eligible options cleanly.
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
        eligible_candidates_table.append(row)

    def _candidate_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        # Place confirmed guardrail-passing uncapped candidates first, ordered by factual objective
        tier = 0 if item["clears_guardrail_and_not_zero_capped"] else 1
        pv = item.get("primary_value")
        if pv is None:
            return (tier, 1, 0.0, item["scope_id"], item["ad_id"])
        if request.objective == "cost_per_outcome":
            return (tier, 0, float(pv), item["scope_id"], item["ad_id"])
        if request.objective == "net_value":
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
