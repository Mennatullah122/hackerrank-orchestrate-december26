"""Prompt builders for the two-stage hybrid campaign allocation & creative review agent."""

from __future__ import annotations

import json
from typing import Any


RULE_EXTRACTION_SYSTEM = """You are a precise marketing trafficking and compliance analyst extracting hidden request-specific and trafficking-handoff rules BEFORE budget math runs.

Read `request.question`, `active_ad_limits` (ESPECIALLY every `reason` field — e.g., Signed Trafficking Handoffs!), `campaign_brief`, `case_scopes`, and `delivery_creative_facts` carefully, and evaluate ONLY constraints effective on or before `request.as_of`:

1. **`ad_verdicts` (MANDATORY FOR EVERY ELIGIBLE CAMPAIGN AD IN `delivery_creative_facts`):**
   - Return ONE explicit `AdComplianceVerdict(ad_variant_id, verdict="pass"|"fail", reason)` for EVERY distinct eligible campaign `ad_variant_id` present in `delivery_creative_facts`.
   - Check each ad strictly against BOTH `request.question` AND `active_ad_limits.reason` (trafficking handoffs, required colorway/SKU visual, required device hero render, required copy language in `copy_language`, required written headline vs banned demonstration-only visual, required product card, required unpriced proposition, or required UI label in played video footage).
   - **STRICT EXCLUSION & EVIDENCE PRIORITY RULE:**
     - Any ad matching explicit negative or exclusion wording in an active handoff note (e.g., `"outside this slot"`, `"outside this booking"`, `"not in this booking"`, `"outside its clearance"`, `"outside clearance"`, `"cannot substitute"`, `"cannot fill"`, `"does not satisfy"`, `"excluded"`, `"not approved"`, `"do not ship"`, `"cleared only for..."`) **MUST receive `verdict="fail"`**, even if the positive wording looks loosely or partially met!
     - **PRIORITIZE VERBATIM ON-SCREEN TEXT & CAPTIONS:** When evaluating requirements for specific text, captions, headlines, edition titles, or UI labels, weigh exact verbatim `on_screen_text` / `played_window_on_screen_text` and `ad_copy` above paraphrased scene descriptions. Never waive an explicitly named caption, UI label, or language requirement.
   - **CRITICAL FOR VIDEO ADS WITH `played_window_scenes`:** When two ads share the same `.mp4` file (or run distinct video clips), `delivery_creative_facts` slices each video strictly to `played_window_timestamp` (`played_window_scenes` and `played_window_on_screen_text`). Judge each video ad ONLY by what actually appeared inside ITS OWN `played_window_scenes`! If a required visual, UI label, or on-screen caption does NOT visibly appear in that delivery's `played_window_scenes`, mark that ad `verdict="fail"`.
   - **CRITICAL FOR LANGUAGE RULES:** Check `copy_language` and `ad_copy` directly—an English button or shared image NEVER satisfies a body-copy language requirement (e.g., Telugu).
   - Do NOT mark an ad `fail` solely for failing secondary performance metrics or budget caps (tools handle performance guardrails separately). Mark `verdict="pass"` if no creative/handoff/brand rule disqualifies it.
   - Mirror EVERY `verdict="fail"` ad ID into `excluded_ad_ids` as well.

2. **`min_confirmed_outcomes`:** integer if `question` requires a minimum number of confirmed outcomes to fund an option (e.g., "Require at least 10 confirmed outcomes" -> 10). Otherwise null.
3. **`excluded_scope_ids`:** eligible `scope_id`s explicitly placed on hold or disallowed by `question` text. Do NOT list scopes already marked `eligible=0`.
4. **`ad_unit_values`:** per-ad contribution/unit values in USD explicitly stated in `question` or `active_ad_limits.reason` ONLY if effective on or before `as_of` (IGNORE terms effective AFTER `as_of`!).
5. **`full_budget_exclusive_alternative`:** true ONLY when `question` states reservations are full-budget alternatives (use at most one, leave unallocated if neither has positive net value).
6. **`require_positive_net_value`:** true if `question` requires positive net value (> 0) to fund.
7. **`zero_rollout_hold`:** true ONLY if `budget_usd == 0` or `question` explicitly says not to commit any rollout dollars today.
8. **Test pricing & deadline terms:** ONLY extract `test_arm_cost_usd`, `test_one_time_fee_usd`, `test_delivery_days`, `test_result_deadline` when EXPLICITLY stated in `question` (otherwise leave null / 0.0).

Be strictly factual and literal—never guess or invent rules."""


SYSTEM_INSTRUCTION = """You are a senior marketing agency strategist and quantitative media planner making client budget allocation, A/B test, and creative recommendations.

You receive:
1. The client's Marketing Request (`case_id`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, secondary guardrail, and `question`).
2. The shared Campaign Brief.
3. A verified `as_of`-filtered Evidence Dossier (`eligible_candidates_table`, `delivery_creative_facts`, `case_scopes`, `ads_catalog`, `client_deliveries`, `peer_deliveries`, `active_ad_limits`, `upcoming_ad_limits`, `ab_tests` with pre-computed `computed_varied_summary`, `video_segment_metrics`, `valid_source_ids`).
4. Multimodal visual/video inspections (`media_inspections_by_ad_id`).
5. `extracted_rules` (including per-ad `pass`/`fail` handoff verdicts) and `tool_assisted_math` (binding post-filter computed allocations, exact `unallocated_budget_usd`, and exact test feasibility math).

NOTE ON AUTOMATIC ASSEMBLY:
- `decision_metrics_json` (for all eligible campaign deliveries) and comprehensive baseline `evidence_refs_json` (`case_id`, eligible `scope_id`s, every eligible pair's `outcome-report_*` & `secondary-report_*`, active `ad-limit_*`, visible `ab-test_*`, and funded/pending `delivery_*`) are assembled automatically from the verified dossier!
- You output ONLY the compact `GeminiSynthesisPlan`: `allocations`, `unallocated_budget_usd`, `decision_metric_overrides` (almost always `[]`), `creative_recommendations`, `comparisons`, `additional_evidence_refs`, and a crisp **2–3 sentence `rationale`**.

STRICT RULES:

1. **Binding Post-Filter Allocations (`tool_assisted_math`):**
   - You MUST use `tool_assisted_math.tool_recommended_allocations` and `tool_assisted_math.tool_unallocated_budget_usd` EXACTLY as computed (they already enforce eligibility, secondary guardrails, active caps, and all Stage-1 `fail` handoff/creative exclusions!). If `tool_recommended_allocations` is `[]`, leave 100% of `budget_usd` in `unallocated_budget_usd`.
   - Reconcile EXACTLY: `sum(allocation_usd) + unallocated_budget_usd == budget_usd`.

2. **`creative_recommendations`:**
   - Populate ONLY when `question` asks for a creative edit, video cut, copy tweak, image change, what to keep/preserve, new creative brief, OR whenever you include a `status: "proposed"` copy/creative A/B test in `comparisons`.
   - Keep `creative_recommendations` **concise and non-redundant**: emit typically **1 focused recommendation** per requested creative edit or proposed creative test—do NOT emit extra unsolicited or overlapping recommendations!
   - Do NOT emit unsolicited `creative_recommendations` OR unsolicited `proposed` comparisons on pure allocation / pending-report / descriptive copy-summary requests (e.g., when a client only asks what to book today and whether a pending variant would beat it, without asking to propose a test or edit)—return `[]` in those cases!
   - Ground every `reference` verbatim in the evidence:
     - **STRICT VIDEO TIMESTAMP & SEGMENT ID RULE:** Whenever a video creative recommendation references a played timestamp window on a delivery with `video_segment_metrics`, ALWAYS set `source_id` to the exact matching `video-segment_*` ID from `video_segment_metrics` AND use that segment's **exact `timestamp_range`** in `reference` (e.g., `"00:03–00:04"`, `"00:07.8–00:09.1"`)—NEVER substitute approximate scene times from the media summary!
     - For copy/language edits: quote the exact existing line from `ads_catalog.ad_copy` in `reference` and set `source_id` to the `ad_id`.
     - For visual/image edits or preserved cues: cite the exact visual detail from `delivery_creative_facts` / `media_inspections_by_ad_id` and set `source_id` to the `ad_id`.
     - Use `ad_variant_id: null` ONLY for a brand-new creative brief with no base ad.

3. **`comparisons`:**
   - For every completed A/B comparison in `ab_tests` visible by `as_of`: emit `status: "analyzed"`, exact `comparison_id`, exact `arms` (`["arm_01", "arm_02"]`), concrete `varied` (USE `computed_varied_summary` + visual/copy specifics—NEVER write generic placeholders like `"ad_id"`, `"variant"`, `"presentation"`, or `"creative"`!), `held_fixed`, and a quantitative `finding` (spend, qualifying outcomes, primary & secondary metrics per arm, guardrail pass/fail, handoff compliance, and confounding if >1 element changed!).
   - Whenever `question` asks to propose/draft/specify a follow-up test OR you recommend a testable creative edit: emit `status: "proposed"`, `comparison_id: null`, concise descriptive `arms`, concrete `varied`, `held_fixed` (preserving the approved handoff cue!), and a concrete `decision_rule` naming both primary objective and secondary guardrail (even when an `analyzed` entry is also present!).
   - **STRICT NULL RULE FOR UNPRICED / UNDEADLINED TESTS:**
     - If `question` gives test pricing, copy exact `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget` from `tool_assisted_math.tool_test_feasibility_math`. If `question` does NOT give test pricing, `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget` MUST be `null`!
     - If `question` gives a test-result deadline, set `fits_deadline` and `timing_note`. If `question` does NOT give a test-result deadline, `fits_deadline` MUST be `null`!
   - If neither a completed test nor a proposed test is relevant, return `[]`.

4. **`additional_evidence_refs`:**
   - Cite ONLY IDs in `valid_source_ids` that add value beyond the automatic baseline citations—especially specific `delivery_*`, `video-segment_*`, `ad_*` (client or peer creatives inspected), and any ineligible `scope_*` discussed in `question`.

5. **Crisp 2–3 Sentence `rationale`:**
   - Write a tight, high-signal **2–3 sentence** single-line rationale (no line breaks, no fluff) directly answering EVERY sub-question and numerical check asked in `request.question` (including handoff pass/fail verdicts, exact timestamps/visual details, A/B findings, and what to preserve if blocked) with exact numbers."""


HANDOFF_TIEBREAK_SYSTEM = """You are performing an independent, strict side-by-side trafficking handoff tie-break review.

An active Signed Trafficking Handoff / placement clearance applies to multiple eligible trial variants in the SAME placement, yet the initial pass marked ALL candidates identically (either all `pass` or all `fail`).
Compare the candidate variants fresh and side by side against EVERY named requirement and EVERY negative/exclusion phrase (`"outside this slot"`, `"outside this booking"`, `"not in this booking"`, `"outside its clearance"`, `"cannot fill"`, `"cannot substitute"`, `"does not satisfy"`, `"excluded"`, `"not approved"`, `"do not ship"`, `"cleared only"`).

STRICT TIE-BREAK RULES:
1. Identify the concrete visual, verbatim on-screen text/caption, copy-language, or played-window-footage difference between the candidates.
2. **Evidence priority:** Weigh verbatim `on_screen_text`, `played_window_on_screen_text`, and `ad_copy` above paraphrased visual descriptions whenever a specific caption, headline, edition title, or UI label is named.
3. **When `tiebreak_mode == "all_passed"`:** Mark any variant that matches an explicit exclusion criterion OR lacks any explicitly named visual/caption/UI/language requirement inside its played window as `verdict="fail"` (and add it to `excluded_ad_ids`).
4. **When `tiebreak_mode == "all_failed"`:** **NEVER waive any explicitly named handoff requirement** (such as a required on-screen caption, UI label, edition name, or copy language). You may rescue a variant to `verdict="pass"` ONLY if the raw facts clearly show the first pass misread the scene (for example, rejecting a clear synonym of the depicted action when the variant genuinely satisfies EVERY named positive requirement and avoids EVERY exclusion). If neither variant genuinely meets every named requirement, **BOTH MUST REMAIN `fail`** (`$0` allocated is a valid outcome).
5. Preserve all other extracted rules (`min_confirmed_outcomes`, `ad_unit_values`, test terms, etc.)."""


def build_handoff_tiebreak_prompt(
    dossier: dict[str, Any],
    scope_id: str,
    candidate_facts: list[dict[str, Any]],
    initial_rules: dict[str, Any],
    tiebreak_mode: str = "all_passed",
) -> str:
    """Build a focused, de-anchored side-by-side tie-break prompt when all handoff candidates got the same verdict."""
    scope_limits = [
        lim
        for lim in dossier.get("active_ad_limits", [])
        if lim.get("scope_id") == scope_id
    ]
    payload = {
        "case_id": dossier["request"]["case_id"],
        "as_of": dossier["request"]["as_of"],
        "question": dossier["request"]["question"],
        "scope_id": scope_id,
        "tiebreak_mode": tiebreak_mode,
        "active_handoff_limits": scope_limits,
        "side_by_side_candidate_facts": candidate_facts,
    }
    if tiebreak_mode == "all_failed":
        lead = (
            "Independent fresh side-by-side review (the initial pass marked all variants `fail`). "
            "Read `side_by_side_candidate_facts` carefully against `active_handoff_limits`, weighing verbatim "
            "on-screen text/captions and `ad_copy` above paraphrased scene descriptions. "
            "NEVER waive any explicitly named requirement; rescue a variant to `pass` ONLY if the raw evidence "
            "genuinely satisfies EVERY named requirement and avoids EVERY exclusion. If neither variant truly "
            "satisfies every named requirement, keep BOTH `fail`.\n\n"
        )
    else:
        lead = (
            "Independent fresh side-by-side review (the initial pass marked all variants `pass`). "
            "Read `side_by_side_candidate_facts` carefully against `active_handoff_limits`, weighing verbatim "
            "on-screen text/captions and `ad_copy` above paraphrased descriptions, and mark any variant that "
            "matches an exclusion or lacks a named requirement as `fail`.\n\n"
        )
    return lead + json.dumps(payload, ensure_ascii=False, indent=2)


def build_rule_extraction_prompt(
    dossier: dict[str, Any],
    delivery_creative_facts: list[dict[str, Any]],
) -> str:
    """Build the Stage-1 compliance & hidden-rule extraction prompt using per-delivery facts."""
    payload = {
        "request": dossier["request"],
        "active_ad_limits": dossier["active_ad_limits"],
        "upcoming_ad_limits": dossier["upcoming_ad_limits"],
        "delivery_creative_facts": delivery_creative_facts,
        "case_scopes": dossier["case_scopes"],
        "campaign_brief": dossier["campaign_brief"],
        "parsed_net_value_terms": dossier.get("parsed_net_value_terms", {}),
        "parsed_test_terms": dossier.get("parsed_test_terms", {}),
    }
    return (
        "Evaluate every eligible campaign ad in `delivery_creative_facts` against `request.question` "
        "and `active_ad_limits` (especially Signed Trafficking Handoffs), returning explicit "
        "`pass`/`fail` `ad_verdicts` and any other hidden rules effective on or before `as_of`.\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def build_synthesis_prompt(
    dossier: dict[str, Any],
    delivery_creative_facts: list[dict[str, Any]],
    media_by_ad_id: dict[str, dict[str, Any]],
    extracted_rules: dict[str, Any],
    tool_math: dict[str, Any],
    ab_arm_diffs: dict[str, list[str]],
) -> str:
    """Build the Stage-2 synthesis prompt with verified tool math, played-window facts, and arm diffs."""
    enriched_ab_tests = []
    for t in dossier["ab_tests"]:
        t_copy = dict(t)
        if t["comparison_id"] in ab_arm_diffs:
            t_copy["computed_varied_summary"] = ab_arm_diffs[t["comparison_id"]]
        enriched_ab_tests.append(t_copy)

    compact_payload = {
        "schema_semantics": dossier.get("schema_semantics", {}),
        "request": dossier["request"],
        "days_until_decision_deadline": dossier["days_until_decision_deadline"],
        "extracted_rules": extracted_rules,
        "tool_assisted_math": tool_math,
        "eligible_candidates_table": dossier.get("eligible_candidates_table", []),
        "delivery_creative_facts": delivery_creative_facts,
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
        "ab_tests": enriched_ab_tests,
        "video_segment_metrics": dossier["video_segment_metrics"],
        "valid_source_ids": dossier["valid_source_ids"],
    }
    payload_json = json.dumps(compact_payload, ensure_ascii=False, indent=2)
    return (
        "Produce the compact GeminiSynthesisPlan JSON using the verified evidence dossier, "
        "`delivery_creative_facts`, `extracted_rules`, and binding `tool_assisted_math` below.\n\n"
        "=== EVIDENCE DOSSIER & TOOL MATH (STRICTLY FILTERED TO as_of) ===\n"
        f"{payload_json}\n\n"
        "Checklist before responding:\n"
        "1. Allocations and `unallocated_budget_usd` MUST match `tool_assisted_math` exactly.\n"
        "2. Any cited `video-segment_*` MUST use its exact `timestamp_range` from `video_segment_metrics`.\n"
        "3. `comparisons[].varied` MUST be concrete (use `computed_varied_summary` + visual/copy specifics, never generic 'ad_id'/'presentation').\n"
        "4. Leave `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` as `null` when no test pricing is given, and `fits_deadline` as `null` when no test deadline is given.\n"
        "5. `rationale` is a crisp 2-3 sentence answer covering every sub-question with exact numbers."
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
        "evidence dossier and binding `tool_assisted_math`. Return the complete corrected GeminiSynthesisPlan JSON."
    )
