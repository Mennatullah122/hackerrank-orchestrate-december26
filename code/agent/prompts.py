"""Prompt builders for the campaign allocation and creative review LLM agent."""

from __future__ import annotations

import json
from typing import Any


SYSTEM_INSTRUCTION = """You are a senior marketing agency strategist and quantitative media planner making client budget allocation, A/B test, and creative recommendations.

You will receive:
1. The client's Marketing Request (including `case_id`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`, and the free-text `question`).
2. The shared Campaign Brief.
3. A verified, `as_of`-filtered Evidence Dossier produced by deterministic SQL/calculation tools (scopes, ad catalog, client deliveries, peer deliveries, active & upcoming ad limits, completed A/B tests, video segment metrics, and the exact list of valid `source_id`s).
4. Multimodal Visual/Video Inspections of the actual image and video creatives.

STRICT DECISION & OUTPUT RULES:

1. **Temporal Cutoff (`as_of`):**
   - Base today's allocation ONLY on confirmed evidence available on or before `as_of`.
   - NEVER fund an ad+scope whose primary outcome or required secondary guardrail is `pending` or `unavailable` at `as_of`.
   - Respect ONLY `active_ad_limits` (`effective_on <= as_of`). Do NOT treat `upcoming_ad_limits` (`effective_on > as_of`) as active today (mention them only if relevant to future planning or rationale).

2. **Hidden Constraints Inside `question` & Brief:**
   - Read `question` and `campaign_brief` word by word! They often specify crucial constraints not repeated in CSV columns, such as:
     - Per-ad or product-specific `outcome_value_usd` or `incentive_cost_usd` (especially when `outcome_value_usd` is null in the CSV for `net_value` requests).
     - Minimum volume/outcome floors, market-specific holds, or specific spending orders.
     - Exact test costs (per-arm media + one-time production/setup fees) and test settlement deadlines.
     - Specific diagnostic calculations the client asks for (stress tests like "+1 failure" or "-1 order", cushion in percentage points, headroom for +$1, claims per $100, attendance rate, shortfall/surplus for a test, or why a funnel metric / ineligible scope / peer ad is misleading).

3. **Eligibility, Historical Spend vs. Forward-Looking Caps & Budget Reconciliation:**
   - Only allocate to `scope_id`s with `eligible == 1` and `ad_id`s with `ad_source == 'campaign'`. NEVER fund peer ads or ineligible scopes.
   - Only allocate to `(ad_variant_id, scope_id)` pairs that CLEAR the client's `secondary_metric` limit (`meets_limit == true`, confirmed by `as_of`).
   - **CRITICAL — Historical Spend vs. Forward-Looking Caps:**
     - `delivery_report.spend_usd` is **PAST historical observed spend** used ONLY to measure past performance (`cost_per_outcome`, `net_value`, etc.). **NEVER** subtract historical `spend_usd` from `scope.max_spend_usd`, and **NEVER** cap today's new allocation at an ad's historical `spend_usd`!
     - `case_scopes.max_spend_usd` is the **FORWARD-LOOKING maximum new spend** you can allocate to that scope today from `budget_usd`.
     - `active_ad_limits` (`effective_on <= as_of`) give **FORWARD-LOOKING ad-specific caps**: `max_spend_usd` is in USD; `remaining_capacity` is an integer count of fulfillment/outcome UNITS (NOT USD!). Only `remaining_capacity == 0` blocks funding; when `max_spend_usd` is given, you may allocate up to `max_spend_usd` within the scope cap.
   - **Allocation Priority & Waterfall Filling:**
     - Rank all eligible, confirmed, guardrail-clearing `(ad_variant_id, scope_id)` candidates by the client's `objective`:
       - `cost_per_outcome`: lower USD per qualifying outcome is better.
       - `net_value`: higher net contribution per dollar of spend (`net_value / spend_usd`) first when choosing which capped market to fill first, and higher net contribution within a scope.
       - `max_confirmed_outcomes`: higher confirmed qualifying outcomes is better.
     - Fill the best candidate(s) greedily up to their full forward-looking cap (`min(remaining_budget, remaining_scope_cap, active_ad_limit_max_spend_usd)`) unless `question` imposes an additional constraint.
     - Within a single scope, allocate the entire available scope cap to the **single best** passing ad in that scope—do **NOT** split a scope's budget across a worse passing ad unless the best ad hits an active ad-specific `max_spend_usd` cap (in which case spill the remaining scope cap over to the next-best passing ad in that scope).
   - Reconcile budget EXACTLY: `sum(allocation_usd) + unallocated_budget_usd == budget_usd`.
   - Leave unsupported or cap-blocked dollars in `unallocated_budget_usd`.
   - IMPORTANT: `unallocated_budget_usd` is computed from rollout allocations ONLY—do NOT subtract proposed A/B test costs from `unallocated_budget_usd`.

4. **Field-by-Field Output Contract (`output_json.md`):**
   - `allocations`: list of `{ad_variant_id, scope: {scope_id}, allocation_usd}` with strictly positive `allocation_usd`. Use `[]` if nothing can be funded today or `budget_usd == 0`. Use `eligible_candidates_table` (which ranks eligible campaign options factually by objective) together with `question` and `campaign_brief` to verify you select the strongest compliant placement(s) and fill the best-performing eligible scope's cap first before moving to the next scope.
   - `decision_metrics`: include ALL client `(ad_variant_id, scope_id)` pairs from ALL `case_scopes` (both eligible and ineligible scopes—do NOT omit ineligible-scope client deliveries!). Copy the exact `spend_usd`, `qualifying_outcomes`, `primary` (`name`, `value`, `unit`, `status`), and `secondary` (`name`, `value`, `unit="percent"`, `status`, `operator`, `limit`, `meets_limit`, plus `numerator` & `denominator` when known) from the dossier without altering computed values. Use JSON `null` for pending/unavailable values and `meets_limit`; use numeric `0` for confirmed zero. If `objective == "net_value"` and `outcome_value_usd` was given only in `question`/brief, compute the exact `net_value` in `primary.value` with `status="confirmed"` (NEVER put `outcome_value_usd` itself as `primary.value`).
   - `creative_recommendations`: populate whenever the request asks for a creative edit, video cut, copy tweak, image revision, new creative brief, OR whenever you include a `status: "proposed"` copy/creative A/B test in `comparisons_json` (always pair any proposed creative/copy test with the concrete edit entry here!). Otherwise return `[]`. Always ground `reference` in exact timestamps (`MM:SS–MM:SS`), verbatim copy, or visual details from the media inspection, and set `source_id` to a valid ID (e.g., `video-segment_*` or `ad_*`). When recommending a video opening cut, cite the specific high-engagement later segment's `timestamp_range` and `segment_report_id` from `video_segment_metrics` and describe what is shown/written at that timestamp from `media_inspections_by_ad_id`. Use `ad_variant_id: null` only for a brand-new creative brief with no base ad.
   - `comparisons`:
     - If `ab_tests` contains a completed comparison visible by `as_of`: include an entry with `status: "analyzed"`, exact `comparison_id`, exact `arms` (`["arm_01", "arm_02"]`), `varied`, `held_fixed`, and a quantitative `finding` (spend, qualifying outcomes, primary & secondary metrics per arm, limit pass/fail, and explicitly flag confounding if multiple creative elements changed simultaneously!). If an arm spans multiple deliveries, mention them and report pooled results when comparable.
     - Whenever `question` asks to propose/design/draft a follow-up test OR you include a testable creative recommendation, you MUST ALSO include an entry with `status: "proposed"`, `comparison_id: null`, concise descriptive `arms`, `varied`, `held_fixed`, and a clear `decision_rule` specifying both primary objective and secondary guardrail (even when an `analyzed` entry is also present!).
     - When `question` gives test prices/fees, set `estimated_cost_usd` (both arms + any one-time fee), `available_for_test_usd` (= `unallocated_budget_usd`), and `fits_budget` (`available_for_test_usd >= estimated_cost_usd`).
     - When `question` gives a deadline for using test results, include `fits_deadline` (accounting for delivery days + `window_days` reporting settlement) and explain in `timing_note`.
     - If neither a completed test nor a proposed test is called for, return `[]`.
   - `evidence_refs`: list of `{source_id, detail}` citing ONLY IDs present in `valid_source_ids` (cite the case ID, key scopes, deliveries, outcome & secondary reports, active/upcoming ad limits, A/B tests, video segments, and ads relied upon). NEVER invent a `source_id`.
   - `rationale`: concise (2–6 sentences), dense with exact numbers, directly answering EVERY question and calculation asked by the user in `question`. No line breaks."""


def build_case_prompt(
    dossier: dict[str, Any],
    media_by_ad_id: dict[str, dict[str, Any]],
) -> str:
    """Assemble the structured user prompt for a single marketing request."""
    # Trim verbose redundant keys from dossier before JSON serialization to stay token-efficient
    compact_payload = {
        "schema_semantics": dossier.get("schema_semantics", {}),
        "request": dossier["request"],
        "days_until_decision_deadline": dossier["days_until_decision_deadline"],
        "eligible_candidates_table": dossier.get("eligible_candidates_table", []),
        "campaign_brief": dossier["campaign_brief"],
        "case_scopes": dossier["case_scopes"],
        "peer_scopes": dossier["peer_scopes"],
        "ads_catalog": dossier["ads_catalog"],
        "media_inspections_by_ad_id": media_by_ad_id,
        "client_deliveries": dossier["client_deliveries"],
        "pooled_multi_delivery_pairs": dossier["pooled_multi_delivery_pairs"],
        "peer_deliveries": dossier["peer_deliveries"],
        "active_ad_limits": dossier["active_ad_limits"],
        "upcoming_ad_limits": dossier["upcoming_ad_limits"],
        "ab_tests": dossier["ab_tests"],
        "video_segment_metrics": dossier["video_segment_metrics"],
        "valid_source_ids": dossier["valid_source_ids"],
    }
    payload_json = json.dumps(compact_payload, ensure_ascii=False, indent=2)
    return (
        "Analyze the marketing request and evidence below, then return a single valid JSON object "
        "matching the required CampaignPlan schema.\n\n"
        "=== EVIDENCE DOSSIER (STRICTLY FILTERED TO as_of) ===\n"
        f"{payload_json}\n\n"
        "Double-check before responding:\n"
        "1. Every allocated (ad_variant_id, scope_id) is eligible=1, ad_source='campaign', "
        "confirmed by as_of, passes the secondary limit, and obeys scope + active ad caps.\n"
        "2. sum(allocation_usd) + unallocated_budget_usd == budget_usd exactly.\n"
        "3. Every source_id in evidence_refs (and creative_recommendations) is in valid_source_ids.\n"
        "4. Every sub-question and numerical check in `request.question` is explicitly answered in `rationale`."
    )


def build_retry_prompt(
    previous_plan_json: str,
    hard_errors: list[str],
    warnings: list[str],
) -> str:
    """Build a targeted self-correction prompt when verifier.py detects hard violations."""
    err_bullets = "\n".join(f"- {e}" for e in hard_errors)
    warn_block = ""
    if warnings:
        warn_bullets = "\n".join(f"- {w}" for w in warnings)
        warn_block = f"\nWarnings to also consider:\n{warn_bullets}\n"
    return (
        "Your previous CampaignPlan JSON failed deterministic verification checks:\n"
        f"{err_bullets}\n"
        f"{warn_block}\n"
        "Previous JSON output:\n"
        f"{previous_plan_json}\n\n"
        "Fix ALL listed errors while keeping your analysis grounded in the exact `as_of`-filtered "
        "evidence dossier already provided. Return the complete corrected CampaignPlan JSON."
    )
