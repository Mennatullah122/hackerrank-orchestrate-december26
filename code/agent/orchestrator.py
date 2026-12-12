"""LLM campaign planning orchestrator with verification retry loop, backoff, and checkpointing."""

from __future__ import annotations

import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from google import genai
from google.genai import types

from agent.prompts import SYSTEM_INSTRUCTION, build_case_prompt, build_retry_prompt
from agent.schemas import CampaignPlan, GeminiCampaignPlan
from agent.trace_logger import TraceLogger
from agent.usage_tracker import UsageTracker
from config import (
    BASE_BACKOFF_SECONDS,
    GEMINI_API_KEY,
    MAX_API_RETRIES,
    MAX_BACKOFF_SECONDS,
    MAX_VERIFIER_RETRIES,
    MAX_WORKERS,
    REASONING_MODEL,
    REASONING_THINKING_BUDGET,
)
from tools.data_store import DataStore, MarketingRequest
from tools.media_inspector import MediaInspector, _extract_tokens, _is_retryable_error
from tools.metrics_engine import build_evidence_dossier
from tools.verifier import VerificationResult, verify_plan

_RETRY_IN_RX = re.compile(r"retry in (\d+(?:\.\d+)?)s", re.I)


def _compute_retry_delay(exc: Exception, attempt: int) -> float:
    m = _RETRY_IN_RX.search(str(exc))
    if m:
        return min(MAX_BACKOFF_SECONDS, float(m.group(1)) + random.uniform(0.5, 2.0))
    return min(
        MAX_BACKOFF_SECONDS,
        BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0, 1.5),
    )


class CampaignOrchestrator:
    """End-to-end LLM + VLM campaign planning agent."""

    def __init__(
        self,
        *,
        data_store: DataStore,
        usage_tracker: UsageTracker,
        trace_logger: TraceLogger,
        model: str = REASONING_MODEL,
        api_key: Optional[str] = None,
    ) -> None:
        key = api_key or GEMINI_API_KEY
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to .env at the repo root or environment variables."
            )
        self.client = genai.Client(api_key=key)
        self.data_store = data_store
        self.usage_tracker = usage_tracker
        self.trace_logger = trace_logger
        self.model = model
        self.media_inspector = MediaInspector(
            client=self.client,
            usage_tracker=self.usage_tracker,
            model=model,
        )

    def _call_reasoning_model(
        self,
        contents: list[Any],
        *,
        case_id: str,
        stage: str,
    ) -> tuple[CampaignPlan, dict[str, Any]]:
        """Invoke Gemini with structured Pydantic output and exponential backoff."""
        last_err: Optional[Exception] = None
        for attempt in range(1, MAX_API_RETRIES + 1):
            t0 = time.monotonic()
            try:
                cfg_kwargs: dict[str, Any] = {
                    "system_instruction": SYSTEM_INSTRUCTION,
                    "temperature": 0.1,
                    "response_mime_type": "application/json",
                    "response_schema": GeminiCampaignPlan,
                }
                if REASONING_THINKING_BUDGET > 0:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                        thinking_budget=REASONING_THINKING_BUDGET
                    )
                response = self.client.models.generate_content(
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
                )
                parsed = response.parsed
                if parsed is None:
                    parsed = GeminiCampaignPlan.model_validate_json(response.text)
                return parsed.to_campaign_plan(), usage_rec
            except Exception as exc:
                last_err = exc
                if attempt < MAX_API_RETRIES and _is_retryable_error(exc):
                    time.sleep(_compute_retry_delay(exc, attempt))
                    continue
                raise
        raise RuntimeError(f"Exhausted retries for {case_id}: {last_err}")

    def solve_case(
        self,
        request: MarketingRequest,
        *,
        force_rerun: bool = False,
    ) -> tuple[CampaignPlan, VerificationResult, bool]:
        """Run the full pipeline for one case. Returns (plan, verification, resumed_from_cache)."""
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

        # 2. Relevance-gated native VLM multimodal inspection (with disk cache)
        media_by_ad_id, media_trace, media_gating_reason = (
            self.media_inspector.inspect_case_media(
                request.case_id, dossier, question=request.question
            )
        )

        # 3. Structured LLM reasoning + bounded verifier self-correction loop
        base_prompt = build_case_prompt(dossier, media_by_ad_id)
        conversation: list[Any] = [base_prompt]
        attempts_log: list[dict[str, Any]] = []

        best_plan: Optional[CampaignPlan] = None
        best_ver: Optional[VerificationResult] = None

        for attempt_idx in range(1, MAX_VERIFIER_RETRIES + 2):
            stage = "case_reasoning" if attempt_idx == 1 else "verifier_retry"
            plan, usage_rec = self._call_reasoning_model(
                conversation,
                case_id=request.case_id,
                stage=stage,
            )
            ver = verify_plan(plan, request, dossier)
            attempts_log.append(
                {
                    "attempt": attempt_idx,
                    "stage": stage,
                    "model": self.model,
                    "usage": usage_rec,
                    "verification": ver.to_dict(),
                    "plan_snapshot": plan.model_dump(),
                }
            )
            best_plan = plan
            best_ver = ver

            if ver.passed:
                break

            if attempt_idx <= MAX_VERIFIER_RETRIES:
                prev_json = json.dumps(plan.model_dump(), ensure_ascii=False)
                retry_msg = build_retry_prompt(prev_json, ver.hard_errors, ver.warnings)
                # Keep original dossier + append model response and verifier feedback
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
