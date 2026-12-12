"""Prompt builders for the two-stage hybrid campaign allocation & creative review agent."""

from __future__ import annotations

import json
from typing import Any


RULE_EXTRACTION_SYSTEM = """You are a precise marketing compliance analyst extracting hidden request-specific rules BEFORE budget math runs.

Read `request.question`, `campaign_brief`, `case_scopes`, `ads_catalog`, `media_inspections_by_ad_id`, and `active_ad_limits` carefully, and extract ONLY constraints that are explicitly stated and effective on or before `request.as_of`:

1. `min_confirmed_outcomes`: integer if the question requires a minimum number of confirmed outcomes to fund an option (e.g., "Require at least 10 confirmed outcomes" -> 10). Otherwise null.
2. `excluded_ad_ids`: list of campaign `ad_id`s that VIOLATE an explicit creative, product, visual, copy, or language requirement in `question` or `brief` (e.g., if placement approval requires "AirPods Max 2 creative", inspect `ad_copy` AND `media_inspections_by_ad_id` and exclude campaign ads showing Apple Watch or a different product!). Do NOT exclude ads merely for failing secondary metrics or caps (tools handle those automatically).
3. `excluded_scope_ids`: list of eligible `scope_id`s explicitly placed on hold or disallowed by `question` text. Do NOT list scopes already marked `eligible=0`.
4. `ad_unit_values`: per-ad contribution/unit values in USD explicitly stated in `question` or `active_ad_limits.reason` ONLY if effective on or before `as_of` (IGNORE any terms effective AFTER `as_of`!).
5. `full_budget_exclusive_alternative`: true ONLY when the question explicitly states reservations are full-budget alternatives (use at most one and leave unallocated if neither offers positive net value).
6. `require_positive_net_value`: true if question states to leave unallocated when net value <= 0.
7. `zero_rollout_hold`: true ONLY if `budget_usd == 0` or the question says not to commit any rollout dollars today.
8. Test pricing & deadline terms if stated in `question`: `test_arm_cost_usd`, `test_num_arms` (default 2), `test_one_time_fee_usd`, `test_delivery_days`, `test_result_deadline` (YYYY-MM-DD).

Be conservative: never invent rules not grounded in the provided text or media."""


SYSTEM_INSTRUCTION = """You are a senior marketing agency strategist and quantitative media planner making client budget allocation, A/B test, and creative recommendations.

You receive:
1. The client's Marketing Request (`case_id`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, secondary guardrail, and `question`).
2. The shared Campaign Brief.
3. A verified `as_of`-filtered Evidence Dossier (`eligible_candidates_table`, `case_scopes`, `ads_catalog`, `client_deliveries`, `peer_deliveries`, `active_ad_limits`, `upcoming_ad_limits`, `ab_tests`, `video_segment_metrics`, `valid_source_ids`).
4. Multimodal visual/video inspections of relevant creatives (`media_inspections_by_ad_id`).
5. `extracted_rules` and `tool_assisted_math` (pre-computed exact greedy allocation after applying extracted rules, exact `unallocated_budget_usd`, and exact test feasibility math).

NOTE ON AUTOMATIC ASSEMBLY:
- `decision_metrics_json` (for all eligible campaign deliveries) and comprehensive baseline `evidence_refs_json` (`case_id`, eligible `scope_id`s, every eligible pair's `outcome-report_*` & `secondary-report_*`, active `ad-limit_*`, and visible `ab-test_*`) are assembled automatically from the verified dossier!
- You output ONLY the compact `GeminiSynthesisPlan`: `allocations`, `unallocated_budget_usd`, `decision_metric_overrides` (almost always `[]`), `creative_recommendations`, `comparisons`, `additional_evidence_refs`, and a crisp **2–3 sentence `rationale`**.

STRICT RULES:

1. **Allocations & Budget Reconciliation (`tool_assisted_math`):**
   - Use `tool_assisted_math.tool_recommended_allocations` and `tool_assisted_math.tool_unallocated_budget_usd` directly unless you find an explicit constraint in `question`/`brief`/`media` that was missed in `extracted_rules`.
   - NEVER subtract historical `delivery.spend_usd` from `scope.max_spend_usd` or `active_ad_limits.max_spend_usd`.
   - NEVER fund ineligible scopes (`eligible != 1`), peer ads (`ad_source != 'campaign'`), pending/unsettled options, or guardrail-failing ads.
   - Reconcile EXACTLY: `sum(allocation_usd) + unallocated_budget_usd == budget_usd`.
   - `unallocated_budget_usd` reflects rollout allocations ONLY (do NOT subtract proposed A/B test costs).

2. **`creative_recommendations`:**
   - Populate ONLY when `question` asks for a creative edit, video cut, copy tweak, image change, what to keep visible, new creative brief, OR whenever you include a `status: "proposed"` copy/creative A/B test in `comparisons`.
   - Do NOT emit unsolicited `creative_recommendations` on pure allocation or descriptive copy-summary requests (e.g., when a client only asks to pull/quote existing ad copy or compare current ads without asking for a creative edit, new creative, or copy/creative A/B test)—return `[]` in those cases.
   - Ground every `reference` verbatim in the evidence:
     - For video opening/cut recommendations: cite the exact `timestamp_range` (e.g. `"00:03–00:04"` or `"00:04–00:07.8"`) AND `segment_report_id` (e.g. `"video-segment_02"`) from `video_segment_metrics`, and describe what is shown/written at that timestamp from `media_inspections_by_ad_id`.
     - For copy edits: quote the exact existing line from `ads_catalog.ad_copy` in `reference` and set `source_id` to the `ad_id`.
     - For visual/image edits or creative requirements: cite the exact visual detail from `media_inspections_by_ad_id` and set `source_id` to the `ad_id`.
     - Use `ad_variant_id: null` ONLY for a brand-new creative brief with no base ad.

3. **`comparisons`:**
   - For every completed A/B comparison in `ab_tests` visible by `as_of`: emit `status: "analyzed"`, exact `comparison_id`, exact `arms` (`["arm_01", "arm_02"]`), `varied`, `held_fixed`, and a quantitative `finding` (spend, qualifying outcomes, primary & secondary metrics per arm, guardrail pass/fail, and explicit confounding callout if >1 element changed!). If an arm spans multiple deliveries, name them and report pooled figures.
   - Whenever `question` asks to propose/draft/specify a test OR you recommend a testable creative edit: emit `status: "proposed"`, `comparison_id: null`, concise descriptive `arms`, `varied`, `held_fixed`, and a concrete `decision_rule` naming both primary objective and secondary guardrail (even when an `analyzed` entry is also present!).
   - When test pricing is given in `question`, copy the exact `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget` from `tool_assisted_math.tool_test_feasibility_math`. If `question` does NOT give test prices, leave `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget` as `null`.
   - When a test-result deadline is given in `question`, include exact `fits_deadline` (using `delivery_days + secondary_window_days`) and `timing_note`. If `question` does NOT give a test-result deadline, leave `fits_deadline` as `null`.
   - If neither a completed test nor a proposed test is relevant, return `[]`.

4. **`additional_evidence_refs`:**
   - Cite ONLY IDs in `valid_source_ids` that add value beyond the automatic baseline citations—especially specific `delivery_*`, `video-segment_*`, `ad_*` (client or peer creatives inspected), and any ineligible `scope_*` discussed in `question`.

5. **Crisp 2–3 Sentence `rationale`:**
   - Write a tight, high-signal **2–3 sentence** single-line rationale (no line breaks, no fluff) that directly answers EVERY sub-question and numerical check asked in `request.question` (e.g., stress tests, headroom/shortfall, ranking order, peer benchmark critique, pending arrival date, or why an ineligible/vanity metric was excluded) with exact numbers."""


def build_rule_extraction_prompt(
    dossier: dict[str, Any],
    media_by_ad_id: dict[str, dict[str, Any]],
) -> str:
    """Build a compact prompt for Stage 1 hidden-rule extraction."""
    payload = {
        "request": dossier["request"],
        "campaign_brief": dossier["campaign_brief"],
        "case_scopes": dossier["case_scopes"],
        "ads_catalog": dossier["ads_catalog"],
        "media_inspections_by_ad_id": media_by_ad_id,
        "active_ad_limits": dossier["active_ad_limits"],
        "upcoming_ad_limits": dossier["upcoming_ad_limits"],
        "parsed_net_value_terms": dossier.get("parsed_net_value_terms", {}),
        "parsed_test_terms": dossier.get("parsed_test_terms", {}),
    }
    return (
        "Extract any explicit request-specific hidden constraints effective on or before `request.as_of`.\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def build_synthesis_prompt(
    dossier: dict[str, Any],
    media_by_ad_id: dict[str, dict[str, Any]],
    extracted_rules: dict[str, Any],
    tool_math: dict[str, Any],
) -> str:
    """Build the Stage 2 synthesis prompt with verified tool math and media inspections."""
    compact_payload = {
        "schema_semantics": dossier.get("schema_semantics", {}),
        "request": dossier["request"],
        "days_until_decision_deadline": dossier["days_until_decision_deadline"],
        "extracted_rules": extracted_rules,
        "tool_assisted_math": tool_math,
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
        "Produce the compact GeminiSynthesisPlan JSON using the verified evidence dossier and "
        "`tool_assisted_math` below.\n\n"
        "=== EVIDENCE DOSSIER & TOOL MATH (STRICTLY FILTERED TO as_of) ===\n"
        f"{payload_json}\n\n"
        "Checklist before responding:\n"
        "1. Allocations match `tool_assisted_math` unless a specific question/brief constraint requires an adjustment, "
        "and `sum(allocation_usd) + unallocated_budget_usd == budget_usd`.\n"
        "2. Creative edits cite exact `video-segment_*` timestamps or verbatim copy/visual details and pair with a `proposed` comparison when testable.\n"
        "3. Every `source_id` in `additional_evidence_refs` and `creative_recommendations` is in `valid_source_ids`.\n"
        "4. `rationale` is a crisp 2-3 sentence answer covering every sub-question and calculation in `request.question`."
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
        "Your previous GeminiSynthesisPlan failed deterministic verification checks:\n"
        f"{err_bullets}\n"
        f"{warn_block}\n"
        "Previous JSON output:\n"
        f"{previous_plan_json}\n\n"
        "Fix ALL listed errors while keeping your analysis grounded in the exact `as_of`-filtered "
        "evidence dossier and `tool_assisted_math`. Return the complete corrected GeminiSynthesisPlan JSON."
    )
