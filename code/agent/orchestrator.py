"""Two-stage hybrid LLM+VLM campaign orchestrator with tool math, verification retries, and checkpointing."""

from __future__ import annotations

import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from google import genai
from google.genai import types
from openai import OpenAI

from agent.prompts import (
    HANDOFF_TIEBREAK_SYSTEM,
    RULE_EXTRACTION_SYSTEM,
    SYSTEM_INSTRUCTION,
    build_handoff_tiebreak_prompt,
    build_retry_prompt,
    build_rule_extraction_prompt,
    build_synthesis_prompt,
)
from agent.schemas import (
    AllocationItem,
    CampaignPlan,
    ComparisonItem,
    CreativeRecommendationItem,
    DecisionMetricItem,
    EvidenceRefItem,
    ExtractedCaseRules,
    GeminiSynthesisPlan,
)
from agent.trace_logger import TraceLogger
from agent.usage_tracker import UsageTracker
from config import (
    BASE_BACKOFF_SECONDS,
    GEMINI_API_KEY,
    GEMINI_PROVIDER_NAME,
    MAX_API_RETRIES,
    MAX_BACKOFF_SECONDS,
    MAX_VERIFIER_RETRIES,
    MAX_WORKERS,
    OPENAI_API_KEY,
    OPENAI_PROVIDER_NAME,
    REASONING_MODEL,
    REASONING_THINKING_BUDGET,
    VISION_MODEL,
)
from tools.data_store import DataStore, MarketingRequest
from tools.media_inspector import MediaInspector, _extract_tokens, _is_retryable_error
from tools.metrics_engine import (
    build_baseline_decision_metrics,
    build_baseline_evidence_refs,
    build_delivery_creative_facts,
    build_evidence_dossier,
    compute_ab_arm_differences,
    compute_tool_allocation_and_test_math,
)
from tools.verifier import (
    VerificationResult,
    _TEST_DDL_RX,
    _TEST_PRICE_RX,
    _TS_PAIR_RX,
    verify_plan,
)

_RETRY_IN_RX = re.compile(r"retry in (\d+(?:\.\d+)?)s", re.I)

# Signals that a request may contain hidden constraints requiring Stage 1 LLM rule extraction
_HIDDEN_RULE_RX = re.compile(
    r"\b("
    r"at least \d+|minimum|unproven|require(?:s|d)?|must use|must show|must feature|"
    r"placement approval|shipped creative|placement review|full[- ]budget|"
    r"at most one|positive net value|signed contribution|effective on|language|spanish|hindi|french|telugu|"
    r"per[- ]arm|each arm|one-time fee|setup fee|production fee|shortfall|"
    r"in time|settle|before booking|only fund|do not fund|exclude|hold back|already assigned|"
    r"handoff|trafficking|inventory requirement|inventory[- ]approved|approved sku|playback window|actually played"
    r")\b",
    re.I,
)
_LIMIT_RULE_RX = re.compile(
    r"\b("
    r"signed trafficking handoff|must show|must visibly|must introduce|do not ship|excluded from this placement|"
    r"excluded from|not approved|only approved|outside this slot|outside this booking|not in this booking|outside its clearance|outside clearance|"
    r"cannot substitute|cannot fill|does not satisfy|requires the|cleared.*only|"
    r"apply the limit to the footage|cross-check this unit|language|body copy|unpriced|"
    r"check the media as served|product card|approved presentation"
    r")\b",
    re.I,
)


def _handoff_scopes(dossier: dict[str, Any]) -> set[str]:
    """Return eligible scope_ids that carry an active creative/trafficking handoff limit."""
    elig_ids = {s["scope_id"] for s in dossier.get("case_scopes", []) if s.get("eligible") == 1}
    matched: set[str] = set()
    for lim in dossier.get("active_ad_limits", []):
        if lim.get("scope_id") in elig_ids and _LIMIT_RULE_RX.search(lim.get("reason", "") or ""):
            matched.add(lim["scope_id"])
    return matched


def _compute_retry_delay(exc: Exception, attempt: int) -> float:
    m = _RETRY_IN_RX.search(str(exc))
    if m:
        return min(MAX_BACKOFF_SECONDS, float(m.group(1)) + random.uniform(0.5, 2.0))
    return min(
        MAX_BACKOFF_SECONDS,
        BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0, 1.5),
    )


def _needs_rule_extraction(request: MarketingRequest, dossier: dict[str, Any]) -> bool:
    """Decide whether to invoke Stage-1 LLM rule extraction before tool math.

    Triggers on question keywords, net_value null CSV values, test pricing/deadlines,
    OR active ad_limits.reason handoff/compliance language.
    """
    if request.objective == "net_value" and request.outcome_value_usd is None:
        return True
    if _HIDDEN_RULE_RX.search(request.question):
        return True
    for lim in dossier.get("active_ad_limits", []):
        if _LIMIT_RULE_RX.search(lim.get("reason", "") or ""):
            return True
    if dossier.get("parsed_net_value_terms", {}).get("full_budget_exclusive_alternative"):
        return True
    if dossier.get("parsed_test_terms", {}).get("per_arm_cost_usd") is not None:
        return True
    if dossier.get("parsed_test_terms", {}).get("result_deadline"):
        return True
    return False


def _assemble_campaign_plan(
    synthesis: GeminiSynthesisPlan,
    request: MarketingRequest,
    dossier: dict[str, Any],
) -> CampaignPlan:
    """Combine verified baseline decision_metrics & evidence_refs with Stage-2 LLM synthesis."""
    base_dms = build_baseline_decision_metrics(request, dossier)

    # Apply any explicit forecast/projection overrides emitted by the LLM
    if synthesis.decision_metric_overrides:
        override_map = {
            (o.ad_variant_id, o.scope_id): o for o in synthesis.decision_metric_overrides
        }
        updated_dms: list[DecisionMetricItem] = []
        for dm in base_dms:
            ov = override_map.get((dm.ad_variant_id, dm.scope.scope_id))
            if ov is not None:
                p_dict = dm.primary.model_dump()
                if ov.primary_value is not None:
                    p_dict["value"] = ov.primary_value
                if ov.primary_status is not None:
                    p_dict["status"] = ov.primary_status
                if ov.forecast_value is not None:
                    p_dict["forecast_value"] = ov.forecast_value
                if ov.lower_bound is not None:
                    p_dict["lower_bound"] = ov.lower_bound
                if ov.upper_bound is not None:
                    p_dict["upper_bound"] = ov.upper_bound
                dm = DecisionMetricItem(
                    ad_variant_id=dm.ad_variant_id,
                    scope=dm.scope,
                    spend_usd=dm.spend_usd,
                    qualifying_outcomes=dm.qualifying_outcomes,
                    primary=dm.primary.__class__.model_validate(p_dict),
                    secondary=dm.secondary,
                )
            updated_dms.append(dm)
        base_dms = updated_dms

    extra_refs = [
        EvidenceRefItem(source_id=r.source_id, detail=r.detail)
        for r in synthesis.additional_evidence_refs
    ]
    # Cite delivery_ids for all funded placements and pending eligible deliveries
    funded_pairs = {(a.ad_variant_id, a.scope.scope_id) for a in synthesis.allocations}
    for d in dossier["client_deliveries"]:
        if d.get("scope_eligible") != 1 or d.get("ad_source") != "campaign":
            continue
        is_funded = (d["ad_id"], d["scope_id"]) in funded_pairs
        is_pending = (
            d["qualifying_outcome"]["status"] == "pending"
            or d["secondary_metric"]["status"] == "pending"
        )
        if is_funded or is_pending:
            extra_refs.append(
                EvidenceRefItem(
                    source_id=d["delivery_id"],
                    detail=(
                        f"{d['ad_id']} ran in {d['scope_id']} on {d['delivery_date']}: "
                        f"${d['spend_usd']:g} spend, {d['impressions']} impressions, {d['clicks']} clicks."
                    ),
                )
            )
    # Also ensure every creative_recommendation.source_id is cited in evidence_refs
    for cr in synthesis.creative_recommendations:
        if cr.source_id:
            extra_refs.append(
                EvidenceRefItem(
                    source_id=cr.source_id,
                    detail=f"Creative reference ({cr.element}): {cr.reference or cr.proposed_change}",
                )
            )
    merged_refs = build_baseline_evidence_refs(request, dossier, extra_refs=extra_refs)

    allocs = [AllocationItem.model_validate(a.model_dump()) for a in synthesis.allocations]

    # Bind cited video-segment_* timestamps strictly to their exact video_segment_metrics bounds
    segs_by_id = {
        s["segment_report_id"]: s
        for v in dossier.get("video_segment_metrics", [])
        for s in v.get("segments", [])
    }
    creatives: list[CreativeRecommendationItem] = []
    for c in synthesis.creative_recommendations:
        c_dict = c.model_dump()
        sid_ref = c_dict.get("source_id")
        if sid_ref and sid_ref in segs_by_id:
            exact_ts = segs_by_id[sid_ref]["timestamp_range"]
            ref_str = (c_dict.get("reference") or "").strip()
            if not ref_str:
                c_dict["reference"] = exact_ts
            elif _TS_PAIR_RX.search(ref_str):
                c_dict["reference"] = _TS_PAIR_RX.sub(exact_ts, ref_str, count=1)
            else:
                c_dict["reference"] = f"{exact_ts} ({ref_str})"
        creatives.append(CreativeRecommendationItem.model_validate(c_dict))

    # Enforce strictly null pricing/deadline fields on proposed tests when unstated in question
    parsed_test = dossier.get("parsed_test_terms", {})
    has_test_price = (
        parsed_test.get("per_arm_cost_usd") is not None
        or bool(_TEST_PRICE_RX.search(request.question))
    )
    has_test_deadline = (
        parsed_test.get("result_deadline") is not None
        or bool(_TEST_DDL_RX.search(request.question))
    )
    comps: list[ComparisonItem] = []
    for c in synthesis.comparisons:
        c_dict = c.model_dump()
        if c_dict.get("status") == "proposed":
            if not has_test_price:
                c_dict["estimated_cost_usd"] = None
                c_dict["available_for_test_usd"] = None
                c_dict["fits_budget"] = None
            if not has_test_deadline:
                c_dict["fits_deadline"] = None
        comps.append(ComparisonItem.model_validate(c_dict))

    return CampaignPlan(
        case_id=synthesis.case_id or request.case_id,
        allocations=allocs,
        unallocated_budget_usd=synthesis.unallocated_budget_usd,
        decision_metrics=base_dms,
        creative_recommendations=creatives,
        comparisons=comps,
        evidence_refs=merged_refs,
        rationale=synthesis.rationale,
    )


class CampaignOrchestrator:
    """End-to-end two-stage hybrid LLM (OpenAI/Gemini) + VLM (Gemini) campaign planning agent."""

    def __init__(
        self,
        *,
        data_store: DataStore,
        usage_tracker: UsageTracker,
        trace_logger: TraceLogger,
        model: str = REASONING_MODEL,
        vision_model: str = VISION_MODEL,
        openai_api_key: Optional[str] = None,
        gemini_api_key: Optional[str] = None,
    ) -> None:
        self.data_store = data_store
        self.usage_tracker = usage_tracker
        self.trace_logger = trace_logger
        self.model = model
        self.vision_model = vision_model
        self.use_openai = not model.lower().strip().startswith("gemini")

        oa_key = openai_api_key or OPENAI_API_KEY
        gm_key = gemini_api_key or GEMINI_API_KEY

        if self.use_openai:
            if not oa_key:
                raise RuntimeError(
                    "OPENAI_API_KEY is not set. Add it to .env at the repo root or environment variables."
                )
            self.openai_client: Optional[OpenAI] = OpenAI(api_key=oa_key)
        else:
            self.openai_client = None

        if not gm_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set (required for native multimodal image/video inspection)."
            )
        self.gemini_client = genai.Client(api_key=gm_key)
        self.media_inspector = MediaInspector(
            client=self.gemini_client,
            usage_tracker=self.usage_tracker,
            model=self.vision_model,
            openai_client=self.openai_client,
            openai_vision_model=self.model if self.use_openai else "gpt-4.1-mini",
        )

    def _call_structured_openai(
        self,
        *,
        system_instruction: str,
        contents: list[Any],
        schema_cls: Any,
        case_id: str,
        stage: str,
    ) -> tuple[Any, dict[str, Any]]:
        """Invoke OpenAI Chat Completions with strict Pydantic Structured Outputs and backoff."""
        assert self.openai_client is not None
        messages: list[dict[str, str]] = [{"role": "system", "content": system_instruction}]
        for item in contents:
            messages.append({"role": "user", "content": str(item)})

        m_low = self.model.lower().strip()
        supports_temp = not (
            m_low.startswith("o1")
            or m_low.startswith("o3")
            or m_low.startswith("o4")
            or m_low.startswith("gpt-5")
        )

        last_err: Optional[Exception] = None
        for attempt in range(1, MAX_API_RETRIES + 1):
            t0 = time.monotonic()
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "response_format": schema_cls,
                }
                if supports_temp:
                    kwargs["temperature"] = 0.1
                response = self.openai_client.chat.completions.parse(**kwargs)
                latency = time.monotonic() - t0

                usage = response.usage
                in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                p_details = getattr(usage, "prompt_tokens_details", None)
                cached_tok = int(getattr(p_details, "cached_tokens", 0) or 0) if p_details else 0

                usage_rec = self.usage_tracker.record_call(
                    case_id=case_id,
                    stage=stage,
                    model=self.model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    latency_s=latency,
                    provider=OPENAI_PROVIDER_NAME,
                )
                msg = response.choices[0].message
                parsed = getattr(msg, "parsed", None)
                if parsed is None:
                    parsed = schema_cls.model_validate_json(msg.content)
                return parsed, usage_rec
            except Exception as exc:
                last_err = exc
                if attempt < MAX_API_RETRIES and _is_retryable_error(exc):
                    time.sleep(_compute_retry_delay(exc, attempt))
                    continue
                raise
        raise RuntimeError(f"Exhausted OpenAI retries for {case_id} ({stage}): {last_err}")

    def _call_structured_gemini(
        self,
        *,
        system_instruction: str,
        contents: list[Any],
        schema_cls: Any,
        case_id: str,
        stage: str,
        thinking_budget: int,
    ) -> tuple[Any, dict[str, Any]]:
        """Invoke Gemini with a strict Pydantic response_schema and exponential backoff."""
        last_err: Optional[Exception] = None
        for attempt in range(1, MAX_API_RETRIES + 1):
            t0 = time.monotonic()
            try:
                cfg_kwargs: dict[str, Any] = {
                    "system_instruction": system_instruction,
                    "temperature": 0.1,
                    "response_mime_type": "application/json",
                    "response_schema": schema_cls,
                }
                if thinking_budget > 0:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                        thinking_budget=thinking_budget
                    )
                response = self.gemini_client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                latency = time.monotonic() - t0
                in_tok, out_tok, cached_tok = _extract_tokens(response)
                usage_rec = self.usage_tracker.record_call(
                    case_id=case_id,
                    stage=stage,
                    model=self.model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    latency_s=latency,
                    provider=GEMINI_PROVIDER_NAME,
                )
                parsed = response.parsed
                if parsed is None:
                    parsed = schema_cls.model_validate_json(response.text)
                return parsed, usage_rec
            except Exception as exc:
                last_err = exc
                if attempt < MAX_API_RETRIES and _is_retryable_error(exc):
                    time.sleep(_compute_retry_delay(exc, attempt))
                    continue
                raise
        raise RuntimeError(f"Exhausted Gemini retries for {case_id} ({stage}): {last_err}")

    def _call_structured_model(
        self,
        *,
        system_instruction: str,
        contents: list[Any],
        schema_cls: Any,
        case_id: str,
        stage: str,
        thinking_budget: int = REASONING_THINKING_BUDGET,
    ) -> tuple[Any, dict[str, Any]]:
        if self.use_openai:
            return self._call_structured_openai(
                system_instruction=system_instruction,
                contents=contents,
                schema_cls=schema_cls,
                case_id=case_id,
                stage=stage,
            )
        return self._call_structured_gemini(
            system_instruction=system_instruction,
            contents=contents,
            schema_cls=schema_cls,
            case_id=case_id,
            stage=stage,
            thinking_budget=thinking_budget,
        )

    def solve_case(
        self,
        request: MarketingRequest,
        *,
        force_rerun: bool = False,
    ) -> tuple[CampaignPlan, VerificationResult, bool]:
        """Run the full hybrid pipeline for one case. Returns (plan, verification, resumed)."""
        t_start = time.monotonic()

        # Check resumable checkpoint first
        if not force_rerun:
            cached_plan = self.trace_logger.load_completed_plan(request.case_id)
            if cached_plan is not None:
                raw_bundle = self.data_store.build_raw_case_bundle(request)
                dossier = build_evidence_dossier(request, raw_bundle)
                ver = verify_plan(cached_plan, request, dossier)
                if ver.passed:
                    return cached_plan, ver, True

        # 1. Deterministic as_of-filtered retrieval & base metric computation
        raw_bundle = self.data_store.build_raw_case_bundle(request)
        dossier = build_evidence_dossier(request, raw_bundle)

        # 2. Relevance-gated native VLM multimodal inspection (+ VideoMetadata clipping for handoff videos)
        handoff_sids = _handoff_scopes(dossier)
        media_by_ad_id, media_by_delivery_id, media_trace, media_gating_reason = (
            self.media_inspector.inspect_case_media(
                request.case_id,
                dossier,
                question=request.question,
                handoff_scope_ids=handoff_sids,
            )
        )

        # 2b. Build structured per-delivery creative & played-window facts in code
        delivery_creative_facts = build_delivery_creative_facts(
            dossier, media_by_ad_id, media_by_delivery_id=media_by_delivery_id
        )

        # 3. Stage 1: LLM compliance & hidden-rule extraction (triggered on question OR ad_limits.reason)
        extracted_rules = ExtractedCaseRules()
        rule_extraction_usage: Optional[dict[str, Any]] = None
        tiebreak_triggered = False
        if _needs_rule_extraction(request, dossier):
            rule_prompt = build_rule_extraction_prompt(dossier, delivery_creative_facts)
            extracted_rules, rule_extraction_usage = self._call_structured_model(
                system_instruction=RULE_EXTRACTION_SYSTEM,
                contents=[rule_prompt],
                schema_cls=ExtractedCaseRules,
                case_id=request.case_id,
                stage="rule_extraction",
                thinking_budget=min(512, REASONING_THINKING_BUDGET),
            )

            # 3b. Automatic side-by-side tie-break re-check if an active handoff scope marked EVERY candidate pass OR EVERY candidate fail
            handoff_sids = _handoff_scopes(dossier)
            if handoff_sids:
                verdict_by_ad = {v.ad_variant_id: v.verdict for v in extracted_rules.ad_verdicts}
                excl_set = set(extracted_rules.excluded_ad_ids)
                for h_sid in sorted(handoff_sids):
                    scope_facts = [
                        f for f in delivery_creative_facts if f.get("scope_id") == h_sid
                    ]
                    scope_ads = sorted({f["ad_variant_id"] for f in scope_facts})
                    if len(scope_ads) >= 2:
                        failed_in_scope = [
                            aid for aid in scope_ads
                            if verdict_by_ad.get(aid) == "fail" or aid in excl_set
                        ]
                        tiebreak_mode = (
                            "all_passed"
                            if len(failed_in_scope) == 0
                            else ("all_failed" if len(failed_in_scope) == len(scope_ads) else "")
                        )
                        if tiebreak_mode:
                            tiebreak_triggered = True
                            tb_prompt = build_handoff_tiebreak_prompt(
                                dossier,
                                h_sid,
                                scope_facts,
                                extracted_rules.model_dump(),
                                tiebreak_mode=tiebreak_mode,
                            )
                            tb_rules, _ = self._call_structured_model(
                                system_instruction=HANDOFF_TIEBREAK_SYSTEM,
                                contents=[tb_prompt],
                                schema_cls=ExtractedCaseRules,
                                case_id=request.case_id,
                                stage="rule_tiebreak",
                                thinking_budget=min(512, REASONING_THINKING_BUDGET),
                            )
                            # Replace verdicts & exclusions for this scope's ads using the tie-break outcome
                            tb_verdict_map = {v.ad_variant_id: v for v in tb_rules.ad_verdicts}
                            merged_verdicts = [
                                tb_verdict_map.get(v.ad_variant_id, v)
                                for v in extracted_rules.ad_verdicts
                            ]
                            seen_v_ads = {v.ad_variant_id for v in merged_verdicts}
                            for v in tb_rules.ad_verdicts:
                                if v.ad_variant_id not in seen_v_ads:
                                    merged_verdicts.append(v)
                            tb_passed_ads = {
                                v.ad_variant_id for v in tb_rules.ad_verdicts if v.verdict == "pass"
                            }
                            merged_excl = sorted(
                                (
                                    (set(extracted_rules.excluded_ad_ids) - tb_passed_ads)
                                    | set(tb_rules.excluded_ad_ids)
                                    | {v.ad_variant_id for v in merged_verdicts if v.verdict == "fail"}
                                )
                                - tb_passed_ads
                            )
                            extracted_rules = extracted_rules.model_copy(
                                update={
                                    "ad_verdicts": merged_verdicts,
                                    "excluded_ad_ids": merged_excl,
                                    "rule_notes": (
                                        (extracted_rules.rule_notes + f" | Tie-break ({tiebreak_mode}): " + tb_rules.rule_notes).strip(" |")
                                    ),
                                }
                            )

            # Enforce strict as_of cutoff on any LLM-extracted ad_unit_values
            extra_vals: dict[str, float] = {}
            for item in extracted_rules.ad_unit_values:
                if item.effective_on and item.effective_on > request.as_of:
                    continue
                extra_vals[item.ad_id] = float(item.unit_value_usd)
            if extra_vals:
                dossier = build_evidence_dossier(
                    request, raw_bundle, extra_ad_unit_values=extra_vals
                )
                delivery_creative_facts = build_delivery_creative_facts(
                    dossier, media_by_ad_id, media_by_delivery_id=media_by_delivery_id
                )

        # 4. Tool-assisted binding allocation & test feasibility math + concrete A/B arm diffs
        tool_math = compute_tool_allocation_and_test_math(request, dossier, extracted_rules)
        ab_arm_diffs = compute_ab_arm_differences(dossier, delivery_creative_facts)

        # 5. Stage 2: Compact LLM synthesis + deterministic assembly + verifier retry loop
        base_prompt = build_synthesis_prompt(
            dossier,
            delivery_creative_facts,
            media_by_ad_id,
            extracted_rules.model_dump(),
            tool_math,
            ab_arm_diffs,
        )
        conversation: list[Any] = [base_prompt]
        attempts_log: list[dict[str, Any]] = []

        best_plan: Optional[CampaignPlan] = None
        best_ver: Optional[VerificationResult] = None

        for attempt_idx in range(1, MAX_VERIFIER_RETRIES + 2):
            stage = "case_reasoning" if attempt_idx == 1 else "verifier_retry"
            synthesis, usage_rec = self._call_structured_model(
                system_instruction=SYSTEM_INSTRUCTION,
                contents=conversation,
                schema_cls=GeminiSynthesisPlan,
                case_id=request.case_id,
                stage=stage,
                thinking_budget=REASONING_THINKING_BUDGET,
            )
            plan = _assemble_campaign_plan(synthesis, request, dossier)
            ver = verify_plan(plan, request, dossier, tool_math=tool_math)
            attempts_log.append(
                {
                    "attempt": attempt_idx,
                    "stage": stage,
                    "model": self.model,
                    "usage": usage_rec,
                    "verification": ver.to_dict(),
                    "synthesis_snapshot": synthesis.model_dump(),
                }
            )
            best_plan = plan
            best_ver = ver

            if ver.passed:
                break

            if attempt_idx <= MAX_VERIFIER_RETRIES:
                prev_json = json.dumps(synthesis.model_dump(), ensure_ascii=False)
                retry_msg = build_retry_prompt(prev_json, ver.hard_errors, ver.warnings)
                conversation = [base_prompt, retry_msg]

        assert best_plan is not None and best_ver is not None

        evidence_summary = {
            "campaign_id": request.campaign_id,
            "brief_file": dossier["campaign_brief"]["filename"],
            "as_of": request.as_of,
            "num_case_scopes": len(dossier["case_scopes"]),
            "num_eligible_scopes": sum(
                1 for s in dossier["case_scopes"] if s.get("eligible") == 1
            ),
            "num_client_deliveries": len(dossier["client_deliveries"]),
            "num_peer_deliveries": len(dossier["peer_deliveries"]),
            "num_active_ad_limits": len(dossier["active_ad_limits"]),
            "num_upcoming_ad_limits": len(dossier["upcoming_ad_limits"]),
            "num_ab_tests": len(dossier["ab_tests"]),
            "num_video_segment_deliveries": len(dossier["video_segment_metrics"]),
            "valid_source_ids_count": len(dossier["valid_source_ids"]),
            "media_gating_reason": media_gating_reason,
            "rule_extraction_triggered": rule_extraction_usage is not None,
            "handoff_tiebreak_triggered": tiebreak_triggered,
            "extracted_rules": extracted_rules.model_dump(),
            "tool_assisted_math": tool_math,
        }

        self.trace_logger.save_trace(
            case_id=request.case_id,
            campaign_id=request.campaign_id,
            as_of=request.as_of,
            question=request.question,
            evidence_summary=evidence_summary,
            media_inspected=media_trace,
            attempts=attempts_log,
            final_plan=best_plan,
            final_verification=best_ver.to_dict(),
            duration_s=time.monotonic() - t_start,
            status="completed" if best_ver.passed else "completed_with_errors",
        )
        return best_plan, best_ver, False

    def run_batch(
        self,
        requests: list[MarketingRequest],
        *,
        max_workers: int = MAX_WORKERS,
        force_rerun: bool = False,
    ) -> list[tuple[MarketingRequest, CampaignPlan, VerificationResult, bool]]:
        """Process a batch of requests with bounded concurrency, preserving input order."""
        total = len(requests)
        results_by_id: dict[str, tuple[MarketingRequest, CampaignPlan, VerificationResult, bool]] = {}
        done_count = 0
        passed_count = 0
        resumed_count = 0

        if max_workers <= 1 or total <= 1:
            for req in requests:
                plan, ver, resumed = self.solve_case(req, force_rerun=force_rerun)
                results_by_id[req.case_id] = (req, plan, ver, resumed)
                done_count += 1
                passed_count += int(ver.passed)
                resumed_count += int(resumed)
                tag = "CACHED" if resumed else ("PASS" if ver.passed else "FAIL")
                print(
                    f"[{done_count:03d}/{total:03d}] {req.case_id} ({req.campaign_id}) -> {tag} "
                    f"(allocs={len(plan.allocations)}, unalloc=${plan.unallocated_budget_usd}, "
                    f"errs={len(ver.hard_errors)})",
                    flush=True,
                )
        else:
            errors_by_id: dict[str, Exception] = {}
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                future_map = {
                    pool.submit(self.solve_case, req, force_rerun=force_rerun): req
                    for req in requests
                }
                for fut in as_completed(future_map):
                    req = future_map[fut]
                    try:
                        plan, ver, resumed = fut.result()
                    except Exception as exc:
                        errors_by_id[req.case_id] = exc
                        done_count += 1
                        print(
                            f"[{done_count:03d}/{total:03d}] {req.case_id} ({req.campaign_id}) -> ERROR: {exc}",
                            flush=True,
                        )
                        continue
                    results_by_id[req.case_id] = (req, plan, ver, resumed)
                    done_count += 1
                    passed_count += int(ver.passed)
                    resumed_count += int(resumed)
                    tag = "CACHED" if resumed else ("PASS" if ver.passed else "FAIL")
                    print(
                        f"[{done_count:03d}/{total:03d}] {req.case_id} ({req.campaign_id}) -> {tag} "
                        f"(allocs={len(plan.allocations)}, unalloc=${plan.unallocated_budget_usd}, "
                        f"errs={len(ver.hard_errors)})",
                        flush=True,
                    )
            if errors_by_id:
                failed_list = sorted(errors_by_id.keys())
                first_exc = errors_by_id[failed_list[0]]
                raise RuntimeError(
                    f"{len(failed_list)} case(s) failed ({failed_list[:10]}); "
                    f"first error: {first_exc}. Re-run to resume from checkpoints."
                ) from first_exc

        print(
            f"\nBatch complete: {done_count}/{total} processed | "
            f"verifier passed={passed_count}/{total} | resumed={resumed_count}",
            flush=True,
        )
        return [results_by_id[req.case_id] for req in requests]
