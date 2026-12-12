"""Pydantic schemas matching dataset/output_json.md and the output.csv contract."""

from __future__ import annotations

import json
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
SecondaryOperator = Literal["<=", ">="]
ComparisonStatus = Literal["analyzed", "proposed"]


def _clean_number(val: Optional[float]) -> Optional[int | float]:
    """Format whole floats cleanly (e.g. 55.0 -> 55) while preserving decimals."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val  # type: ignore[return-value]
    if isinstance(val, int):
        return val
    if float(val).is_integer():
        return int(round(val))
    return round(float(val), 4)


class ScopeRef(BaseModel):
    model_config = ConfigDict(extra="allow")
    scope_id: str


class AllocationItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: float

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        d["allocation_usd"] = _clean_number(self.allocation_usd)
        return d


class PrimaryMetric(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    value: Optional[float] = None
    unit: str
    status: MetricStatus

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        # Always preserve required keys, including null value when pending/unavailable
        d["name"] = self.name
        d["value"] = _clean_number(self.value) if self.value is not None else None
        d["unit"] = self.unit
        d["status"] = self.status
        return d


class SecondaryMetric(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    value: Optional[float] = None
    unit: str = "percent"
    status: MetricStatus
    operator: SecondaryOperator
    limit: float
    meets_limit: Optional[bool] = None
    numerator: Optional[int] = None
    denominator: Optional[int] = None

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        d["name"] = self.name
        d["value"] = _clean_number(self.value) if self.value is not None else None
        d["unit"] = self.unit
        d["status"] = self.status
        d["operator"] = self.operator
        d["limit"] = _clean_number(self.limit)
        d["meets_limit"] = self.meets_limit
        if self.numerator is not None:
            d["numerator"] = int(self.numerator)
        if self.denominator is not None:
            d["denominator"] = int(self.denominator)
        return d


class DecisionMetricItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    ad_variant_id: str
    scope: ScopeRef
    spend_usd: Optional[float] = None
    qualifying_outcomes: Optional[int] = None
    primary: PrimaryMetric
    secondary: SecondaryMetric

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        d["ad_variant_id"] = self.ad_variant_id
        d["scope"] = self.scope.model_dump(exclude_none=True)
        if self.spend_usd is not None:
            d["spend_usd"] = _clean_number(self.spend_usd)
        if self.qualifying_outcomes is not None:
            d["qualifying_outcomes"] = int(self.qualifying_outcomes)
        d["primary"] = self.primary.to_output_dict()
        d["secondary"] = self.secondary.to_output_dict()
        return d


class CreativeRecommendationItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    ad_variant_id: Optional[str] = None
    element: str
    proposed_change: str
    reference: Optional[str] = None
    reason: Optional[str] = None
    source_id: Optional[str] = None

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        # Preserve ad_variant_id even when null (for brand-new creative ideas)
        d["ad_variant_id"] = self.ad_variant_id
        d["element"] = self.element
        d["proposed_change"] = self.proposed_change
        return d


class ComparisonItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: ComparisonStatus
    comparison_id: Optional[str] = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    estimated_cost_usd: Optional[float] = None
    available_for_test_usd: Optional[float] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None

    def to_output_dict(self) -> dict[str, Any]:
        d = self.model_dump(exclude_none=True)
        # Always include comparison_id (null for proposed tests)
        d["status"] = self.status
        d["comparison_id"] = self.comparison_id
        d["arms"] = self.arms
        d["varied"] = self.varied
        d["held_fixed"] = self.held_fixed
        if self.estimated_cost_usd is not None:
            d["estimated_cost_usd"] = _clean_number(self.estimated_cost_usd)
        if self.available_for_test_usd is not None:
            d["available_for_test_usd"] = _clean_number(self.available_for_test_usd)
        return d


class EvidenceRefItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    source_id: str
    detail: str

    def to_output_dict(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "detail": self.detail}


class CampaignPlan(BaseModel):
    """Complete structured decision output for one marketing request."""

    model_config = ConfigDict(extra="ignore")

    case_id: str
    allocations: list[AllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float
    decision_metrics: list[DecisionMetricItem] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationItem] = Field(default_factory=list)
    comparisons: list[ComparisonItem] = Field(default_factory=list)
    evidence_refs: list[EvidenceRefItem] = Field(default_factory=list)
    rationale: str

    def to_csv_row(self) -> dict[str, Any]:
        """Serialize to an output.csv row with compact, single-line JSON cells."""
        def dumps(items: list[dict[str, Any]]) -> str:
            return json.dumps(items, ensure_ascii=False, separators=(",", ":"))

        unalloc = _clean_number(self.unallocated_budget_usd)
        rationale_clean = " ".join(self.rationale.split())

        return {
            "case_id": self.case_id,
            "allocations_json": dumps([a.to_output_dict() for a in self.allocations]),
            "unallocated_budget_usd": unalloc,
            "decision_metrics_json": dumps([m.to_output_dict() for m in self.decision_metrics]),
            "creative_recommendations_json": dumps(
                [c.to_output_dict() for c in self.creative_recommendations]
            ),
            "comparisons_json": dumps([c.to_output_dict() for c in self.comparisons]),
            "evidence_refs_json": dumps([e.to_output_dict() for e in self.evidence_refs]),
            "rationale": rationale_clean,
        }


# ---------------------------------------------------------------------------
# Strict Gemini structured-output schemas (no extra='allow' / additionalProperties)
# ---------------------------------------------------------------------------


class VideoScene(BaseModel):
    start_sec: float = Field(description="Start time in seconds from start of video.")
    end_sec: float = Field(description="End time in seconds from start of video.")
    timestamp_range: str = Field(description="Formatted timestamp range, e.g. '00:00–00:03' or '00:04–00:07.8'.")
    description: str = Field(description="Concrete visual action/scene shown in this segment.")
    on_screen_text: Optional[str] = Field(default=None, description="Exact text overlay shown during this segment, if any.")


class MediaInspectionResult(BaseModel):
    """Structured multimodal analysis persisted in code/cache/media_index.json."""

    media_type: Literal["image", "video"]
    summary: str = Field(description="Concise factual summary of what viewers see and hear.")
    visual_elements: list[str] = Field(
        default_factory=list,
        description="Key objects, people, exact item counts (e.g. '1 oolong cup'), framing, and setting.",
    )
    on_screen_text: list[str] = Field(
        default_factory=list,
        description="Exact visible headlines, captions, offers, discounts, incentives, prices, badges, or disclaimers.",
    )
    cta_visual: Optional[str] = Field(
        default=None, description="Visible button, app prompt, or call-to-action shown in the creative."
    )
    audio_or_captions: Optional[str] = Field(
        default=None, description="Summary of spoken audio or voiceover for videos (null for images)."
    )
    video_scenes: list[VideoScene] = Field(
        default_factory=list,
        description="Chronological scene-by-scene breakdown with timestamps for videos (empty for images).",
    )
    notable_creative_details: list[str] = Field(
        default_factory=list,
        description="Specific details that could matter for A/B tests, benchmarks, or edits (e.g., bundled incentives, demo timing, product framing).",
    )


class GeminiScopeRef(BaseModel):
    scope_id: str


class GeminiAllocationItem(BaseModel):
    ad_variant_id: str
    scope: GeminiScopeRef
    allocation_usd: float


class GeminiPrimaryMetric(BaseModel):
    name: str
    value: Optional[float] = None
    unit: str
    status: MetricStatus
    forecast_value: Optional[float] = None
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None


class GeminiSecondaryMetric(BaseModel):
    name: str
    value: Optional[float] = None
    unit: str = "percent"
    status: MetricStatus
    operator: SecondaryOperator
    limit: float
    meets_limit: Optional[bool] = None
    numerator: Optional[int] = None
    denominator: Optional[int] = None


class GeminiDecisionMetricItem(BaseModel):
    ad_variant_id: str
    scope: GeminiScopeRef
    spend_usd: Optional[float] = None
    qualifying_outcomes: Optional[int] = None
    primary: GeminiPrimaryMetric
    secondary: GeminiSecondaryMetric


class GeminiCreativeRecommendationItem(BaseModel):
    ad_variant_id: Optional[str] = None
    element: str
    proposed_change: str
    reference: Optional[str] = None
    reason: Optional[str] = None
    source_id: Optional[str] = None


class GeminiComparisonItem(BaseModel):
    status: ComparisonStatus
    comparison_id: Optional[str] = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    estimated_cost_usd: Optional[float] = None
    available_for_test_usd: Optional[float] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None
    sample_size_note: Optional[str] = None
    timing_note: Optional[str] = None


class GeminiEvidenceRefItem(BaseModel):
    source_id: str
    detail: str


class ExtractedAdUnitValue(BaseModel):
    ad_id: str
    unit_value_usd: float
    effective_on: Optional[str] = None
    source_note: Optional[str] = None


class AdComplianceVerdict(BaseModel):
    ad_variant_id: str
    verdict: Literal["pass", "fail"]
    reason: str = Field(
        description="Concise 1-line factual reason citing copy language, visual detail, or played video footage."
    )


class ExtractedCaseRules(BaseModel):
    """Structured hidden constraints and per-ad compliance verdicts extracted by Stage-1 LLM."""

    ad_verdicts: list[AdComplianceVerdict] = Field(
        default_factory=list,
        description="Explicit pass/fail compliance verdict for every eligible campaign ad_variant_id against question + active_ad_limits.reason.",
    )
    min_confirmed_outcomes: Optional[int] = Field(
        default=None,
        description="Minimum confirmed qualifying outcomes required to fund an ad (e.g., 10 if 'Require at least 10 confirmed outcomes').",
    )
    excluded_ad_ids: list[str] = Field(
        default_factory=list,
        description="Campaign ad_ids disqualified by a specific question/brief/creative rule (e.g., fails mandatory product/visual creative or language requirement).",
    )
    excluded_scope_ids: list[str] = Field(
        default_factory=list,
        description="Eligible scope_ids explicitly excluded or placed on hold by question text.",
    )
    ad_unit_values: list[ExtractedAdUnitValue] = Field(
        default_factory=list,
        description="Per-ad contribution/unit values effective on or before as_of, extracted from question or active_ad_limits.",
    )
    full_budget_exclusive_alternative: bool = Field(
        default=False,
        description="True when question states reservations are full-budget alternatives (pick at most one, leave unallocated if none has positive net value).",
    )
    require_positive_net_value: bool = Field(
        default=False,
        description="True when question requires positive net value (> 0) to fund.",
    )
    zero_rollout_hold: bool = Field(
        default=False,
        description="True when question explicitly states no new rollout spend should be booked today.",
    )
    test_arm_cost_usd: Optional[float] = Field(
        default=None,
        description="Media cost per A/B test arm in USD when stated in question.",
    )
    test_num_arms: int = Field(
        default=2,
        description="Number of arms in the proposed A/B test (usually 2).",
    )
    test_one_time_fee_usd: float = Field(
        default=0.0,
        description="One-time setup/production/creative fee in USD for the proposed test, if stated.",
    )
    test_delivery_days: Optional[int] = Field(
        default=None,
        description="Number of delivery days needed for a proposed test, if stated in question.",
    )
    test_result_deadline: Optional[str] = Field(
        default=None,
        description="ISO date (YYYY-MM-DD) by which proposed test results must settle, if stated in question.",
    )
    rule_notes: str = Field(
        default="",
        description="Brief 1-2 sentence summary of any extracted hidden constraints and why.",
    )


class GeminiDecisionMetricOverride(BaseModel):
    """Optional per-pair projection/forecast override only when question explicitly requests forecasts."""

    ad_variant_id: str
    scope_id: str
    primary_value: Optional[float] = None
    primary_status: Optional[MetricStatus] = None
    forecast_value: Optional[float] = None
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None


class GeminiSynthesisPlan(BaseModel):
    """Compact Stage-2 LLM output assembled with exact baseline decision_metrics and evidence_refs."""

    case_id: str
    allocations: list[GeminiAllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float
    decision_metric_overrides: list[GeminiDecisionMetricOverride] = Field(
        default_factory=list,
        description="Usually empty; only populate if question asks for projected/forecast values on specific pairs.",
    )
    creative_recommendations: list[GeminiCreativeRecommendationItem] = Field(default_factory=list)
    comparisons: list[GeminiComparisonItem] = Field(default_factory=list)
    additional_evidence_refs: list[GeminiEvidenceRefItem] = Field(
        default_factory=list,
        description="Additional source_id citations (e.g., delivery_*, video-segment_*, ad_*, or extra claim details) to merge with baseline evidence_refs.",
    )
    rationale: str = Field(
        description="Crisp 2-3 sentence rationale directly answering every question with exact numbers."
    )


class GeminiCampaignPlan(BaseModel):
    """Strict Gemini response_schema model convertible to CampaignPlan."""

    case_id: str
    allocations: list[GeminiAllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float
    decision_metrics: list[GeminiDecisionMetricItem] = Field(default_factory=list)
    creative_recommendations: list[GeminiCreativeRecommendationItem] = Field(default_factory=list)
    comparisons: list[GeminiComparisonItem] = Field(default_factory=list)
    evidence_refs: list[GeminiEvidenceRefItem] = Field(default_factory=list)
    rationale: str

    def to_campaign_plan(self) -> CampaignPlan:
        return CampaignPlan.model_validate(self.model_dump())
