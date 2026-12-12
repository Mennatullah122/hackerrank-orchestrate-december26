"""Native Gemini multimodal creative inspector with persistent disk cache."""

from __future__ import annotations

import base64
import json
import mimetypes
import random
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from google import genai
from google.genai import types

from agent.schemas import MediaInspectionResult
from agent.usage_tracker import UsageTracker
from config import (
    BASE_BACKOFF_SECONDS,
    DATASET_DIR,
    GEMINI_PROVIDER_NAME,
    MAX_API_RETRIES,
    MAX_BACKOFF_SECONDS,
    MEDIA_CACHE_PATH,
    OPENAI_PROVIDER_NAME,
    VISION_MODEL,
)

# Visual / video / creative / peer / product-creative cues indicating multimodal inspection can change the decision
_VISUAL_CUE_RX = re.compile(
    r"\b("
    r"video|timestamp|opening|opener|scene|shot|clip|cut|cuts|playback|segment|"
    r"image|product still|which still|the still|shoe still|stills|visual|framing|cup|cups|photo|picture|background|on[- ]screen|"
    r"carousel|thumbnail|product demo|video demo|audio|voiceover|caption|creative edit|"
    r"new creative|creative brief|designer|borrow|peer|competitor|benchmark|lift the local creative|"
    r"viewer|viewers|saw|heard|shown first|keep visible|shipped creative|placement review|"
    r"what exactly should we keep|creative to use|must show|must feature|showcasing|depicts|packaging|logo|banner|"
    r"render|artwork|product card|handoff|footage|edits actually shown"
    r")\b",
    re.I,
)
_PEER_CUE_RX = re.compile(r"\b(peer|competitor|benchmark|borrow|similar company)\b", re.I)
_AB_VISUAL_RX = re.compile(
    r"\b(video|image|still|visual|framing|composition|opening|media|thumbnail|scene|cut|attachment|cup|photo|presentation|playback)\b",
    re.I,
)
_LIMIT_VISUAL_CUE_RX = re.compile(
    r"\b("
    r"signed trafficking handoff|must show|must visibly|must introduce|do not ship|excluded from this placement|"
    r"not approved|only approved|outside this slot|outside its clearance|outside clearance|"
    r"cannot substitute|cannot fill|does not satisfy|cleared only|"
    r"check the media as served|footage that actually played|"
    r"still|render|image|artwork|screen|visual|video|colorway|upper|swoosh|headline|caption|"
    r"cup|phone|device|product card|tilt|green[- ]topped|quick share|same phones|laptop|table|pdf|cover|train rider|pack shot"
    r")\b",
    re.I,
)


def decide_media_inspection(
    question: str,
    dossier: dict[str, Any],
) -> tuple[bool, set[str], str]:
    """Determine whether fresh VLM inspection is relevant for this case and which ad_ids to inspect.

    Returns:
        (should_inspect_new, target_ad_ids, reason)
    """
    reasons: list[str] = []
    q_visual = bool(_VISUAL_CUE_RX.search(question))
    q_peer = bool(_PEER_CUE_RX.search(question))
    if q_visual:
        reasons.append("question_visual_or_creative_cue")
    if q_peer:
        reasons.append("question_peer_creative_cue")

    ab_visual = False
    for test in dossier.get("ab_tests", []):
        for arm in test.get("arms", []):
            if _AB_VISUAL_RX.search(arm.get("changed_element", "") or ""):
                ab_visual = True
                break
    if ab_visual:
        reasons.append("ab_test_visual_change")

    limit_visual = False
    for lim in dossier.get("active_ad_limits", []):
        if _LIMIT_VISUAL_CUE_RX.search(lim.get("reason", "") or ""):
            limit_visual = True
            break
    if limit_visual:
        reasons.append("ad_limit_handoff_visual_cue")

    should_inspect = bool(reasons)
    if not should_inspect:
        return False, set(), "tabular_allocation_only"

    # Target all ads involved in client deliveries, active limits, and A/B tests (plus peer ads if peer-relevant)
    target_ads: set[str] = {d["ad_id"] for d in dossier.get("client_deliveries", [])}
    for lim in dossier.get("active_ad_limits", []):
        if lim.get("ad_id"):
            target_ads.add(lim["ad_id"])
    for test in dossier.get("ab_tests", []):
        for arm in test.get("arms", []):
            target_ads.update(arm.get("ad_ids", []))
    if q_peer:
        target_ads.update(d["ad_id"] for d in dossier.get("peer_deliveries", []))
        target_ads.update(
            a["ad_id"] for a in dossier.get("ads_catalog", []) if a.get("ad_source") == "peer"
        )
    if not target_ads:
        target_ads = {a["ad_id"] for a in dossier.get("ads_catalog", [])}

    return True, target_ads, ",".join(reasons)


MEDIA_INSPECTION_PROMPT = """You are inspecting a marketing ad creative asset (image or video) for an agency budget and creative review.
Be strictly factual, literal, and thorough—do not speculate beyond what is visibly or audibly present.

Focus on details that affect trafficking approval, marketing decisions, A/B comparisons, and creative edits:
1. Visual elements: people, products, exact colors/colorways (e.g., white shoe upper with contrasting Swoosh vs dark shoe; dark phone hero vs silver front-and-back render; green-topped matcha cups vs single oolong cup), exact item counts, framing, background, and device/app UI screens.
2. On-screen text: transcribe EVERY visible headline, caption, UI label (e.g., "Quick Share", "Same phones"), offer, price/dollar figure (note clearly if prices ARE or ARE NOT shown!), discount, badge, or disclaimer verbatim.
3. Call to action (CTA): any visible button, prompt, or interactive UI element.
4. For videos ONLY: provide a fine-grained chronological `video_scenes` breakdown from 0.0s to the end of the video (splitting every ~1.5-2.0s or whenever the shot or on-screen text changes!) with accurate `start_sec`, `end_sec`, `timestamp_range` (`MM:SS–MM:SS` or `MM:SS–MM:SS.t`), describing each shot, UI label, and exact verbatim `on_screen_text` visible during THAT specific window.
5. Notable creative details: flag product colorways, whether pricing appears on screen, specific UI screen labels, demonstration-only tilt visuals vs written safety headlines, bundled incentives, or delayed demos.

Return ONLY valid JSON matching the requested schema."""


_RETRY_IN_RX = re.compile(r"retry in (\d+(?:\.\d+)?)s", re.I)


def _is_daily_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "perday" in msg or "requests per day" in msg


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    # Daily quota exhaustion cannot be resolved by short backoff retries — fail fast
    if _is_daily_quota_error(exc):
        return False
    retry_signals = (
        "429",
        "resource_exhausted",
        "rate limit",
        "quota",
        "500",
        "502",
        "503",
        "504",
        "unavailable",
        "deadline",
        "timeout",
        "connection",
        "disconnected",
        "getaddrinfo",
        "reset by peer",
    )
    return any(s in msg for s in retry_signals)


def _media_retry_delay(exc: Exception, attempt: int) -> float:
    m = _RETRY_IN_RX.search(str(exc))
    if m:
        return min(MAX_BACKOFF_SECONDS, float(m.group(1)) + random.uniform(0.5, 2.0))
    return min(
        MAX_BACKOFF_SECONDS,
        BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0, 1.0),
    )


def _extract_tokens(response: Any) -> tuple[int, int, int]:
    """Return (input_tokens, billable_output_tokens, cached_tokens) from Gemini response."""
    um = getattr(response, "usage_metadata", None)
    if um is None:
        return 0, 0, 0
    in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
    cand_tok = int(getattr(um, "candidates_token_count", 0) or 0)
    thought_tok = int(getattr(um, "thoughts_token_count", 0) or 0)
    cached_tok = int(getattr(um, "cached_content_token_count", 0) or 0)
    # Thinking tokens are billed at the output token rate in Gemini 2.5
    return in_tok, cand_tok + thought_tok, cached_tok


class MediaInspector:
    """Inspects .jpg/.mp4 ad assets with Gemini VLM (+ OpenAI image fallback) and caches on disk."""

    def __init__(
        self,
        client: genai.Client,
        usage_tracker: UsageTracker,
        cache_path: Path = MEDIA_CACHE_PATH,
        dataset_dir: Path = DATASET_DIR,
        model: str = VISION_MODEL,
        openai_client: Optional[Any] = None,
        openai_vision_model: str = "gpt-4.1-mini",
        min_gemini_interval_s: float = 4.2,
    ) -> None:
        self.client = client
        self.usage_tracker = usage_tracker
        self.cache_path = cache_path
        self.dataset_dir = dataset_dir
        self.model = model
        self.openai_client = openai_client
        self.openai_vision_model = openai_vision_model
        self.min_gemini_interval_s = min_gemini_interval_s
        self._cache_lock = threading.Lock()
        self._path_locks: dict[str, threading.Lock] = {}
        self._gemini_pace_lock = threading.Lock()
        self._last_gemini_call_ts = 0.0
        self._gemini_daily_exhausted = False
        self._cache: dict[str, dict[str, Any]] = self._load_cache()

    def _pace_gemini_call(self) -> None:
        """Space fresh Gemini VLM calls to stay gently below 15 RPM under concurrency."""
        if self.min_gemini_interval_s <= 0:
            return
        with self._gemini_pace_lock:
            now = time.monotonic()
            wait = self.min_gemini_interval_s - (now - self._last_gemini_call_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_gemini_call_ts = time.monotonic()

    def _inspect_image_with_openai(
        self,
        raw_bytes: bytes,
        mime_type: str,
        prompt_text: str,
        case_id: str,
    ) -> dict[str, Any]:
        """Fallback image inspection via OpenAI gpt-4.1-mini vision when Gemini daily quota is hit."""
        assert self.openai_client is not None
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{b64}"
        last_err: Optional[Exception] = None
        for attempt in range(1, MAX_API_RETRIES + 1):
            t0 = time.monotonic()
            try:
                response = self.openai_client.chat.completions.parse(
                    model=self.openai_vision_model,
                    temperature=0.0,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt_text},
                                {"type": "image_url", "image_url": {"url": data_url}},
                            ],
                        }
                    ],
                    response_format=MediaInspectionResult,
                )
                latency = time.monotonic() - t0
                usage = response.usage
                in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                p_details = getattr(usage, "prompt_tokens_details", None)
                cached_tok = int(getattr(p_details, "cached_tokens", 0) or 0) if p_details else 0
                self.usage_tracker.record_call(
                    case_id=case_id,
                    stage="media_inspection_fallback",
                    model=self.openai_vision_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    latency_s=latency,
                    provider=OPENAI_PROVIDER_NAME,
                )
                msg = response.choices[0].message
                parsed = getattr(msg, "parsed", None)
                if parsed is None:
                    parsed = MediaInspectionResult.model_validate_json(msg.content)
                return parsed.model_dump()
            except Exception as exc:
                last_err = exc
                if attempt < MAX_API_RETRIES and _is_retryable_error(exc):
                    time.sleep(_media_retry_delay(exc, attempt))
                    continue
                raise
        raise RuntimeError(f"OpenAI vision fallback failed: {last_err}")

    def _load_cache(self) -> dict[str, dict[str, Any]]:
        if not self.cache_path.exists():
            return {}
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_cache_locked(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(self._cache, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        tmp.replace(self.cache_path)

    def _get_path_lock(self, norm_path: str) -> threading.Lock:
        with self._cache_lock:
            lock = self._path_locks.get(norm_path)
            if lock is None:
                lock = threading.Lock()
                self._path_locks[norm_path] = lock
            return lock

    def inspect_asset(
        self,
        media_path: str,
        case_id: str,
        ad_context: Optional[dict[str, Any]] = None,
    ) -> tuple[dict[str, Any], bool]:
        """Inspect one media asset (cached by media_path). Returns (analysis_dict, cache_hit)."""
        norm_path = media_path.replace("\\", "/").strip()
        if not norm_path:
            return {}, True

        with self._cache_lock:
            if norm_path in self._cache:
                return self._cache[norm_path]["analysis"], True

        path_lock = self._get_path_lock(norm_path)
        with path_lock:
            # Double-check after acquiring per-asset lock
            with self._cache_lock:
                if norm_path in self._cache:
                    return self._cache[norm_path]["analysis"], True

            abs_path = (self.dataset_dir / norm_path).resolve()
            if not abs_path.exists():
                return {"error": f"Media file not found: {norm_path}"}, False

            suffix = abs_path.suffix.lower()
            if suffix in (".jpg", ".jpeg"):
                mime_type = "image/jpeg"
                media_kind = "image"
            elif suffix == ".png":
                mime_type = "image/png"
                media_kind = "image"
            elif suffix == ".mp4":
                mime_type = "video/mp4"
                media_kind = "video"
            else:
                mime_type = mimetypes.guess_type(str(abs_path))[0] or "application/octet-stream"
                media_kind = "video" if mime_type.startswith("video/") else "image"

            raw_bytes = abs_path.read_bytes()
            context_note = ""
            if ad_context:
                context_note = (
                    f"\nAsset path: {norm_path}\n"
                    f"Brand: {ad_context.get('brand', '')} | Source: {ad_context.get('ad_source', '')}\n"
                    f"Media type: {media_kind}\n"
                )

            prompt_text = MEDIA_INSPECTION_PROMPT + context_note
            used_model = self.model
            analysis_dict: Optional[dict[str, Any]] = None

            # If Gemini daily quota was already exhausted earlier in this run, route images straight to OpenAI fallback
            if self._gemini_daily_exhausted and media_kind == "image" and self.openai_client is not None:
                analysis_dict = self._inspect_image_with_openai(
                    raw_bytes, mime_type, prompt_text, case_id
                )
                used_model = self.openai_vision_model
            else:
                part_media = types.Part.from_bytes(data=raw_bytes, mime_type=mime_type)
                last_err: Optional[Exception] = None
                for attempt in range(1, MAX_API_RETRIES + 1):
                    self._pace_gemini_call()
                    t0 = time.monotonic()
                    try:
                        cfg_kwargs: dict[str, Any] = {
                            "temperature": 0.0,
                            "response_mime_type": "application/json",
                            "response_schema": MediaInspectionResult,
                        }
                        if "lite" not in self.model.lower():
                            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=512)
                        response = self.client.models.generate_content(
                            model=self.model,
                            contents=[part_media, prompt_text],
                            config=types.GenerateContentConfig(**cfg_kwargs),
                        )
                        latency = time.monotonic() - t0
                        in_tok, out_tok, cached_tok = _extract_tokens(response)
                        self.usage_tracker.record_call(
                            case_id=case_id,
                            stage="media_inspection",
                            model=self.model,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            cached_tokens=cached_tok,
                            latency_s=latency,
                            provider=GEMINI_PROVIDER_NAME,
                        )
                        parsed = response.parsed
                        if parsed is None:
                            parsed = MediaInspectionResult.model_validate_json(response.text)
                        analysis_dict = parsed.model_dump()
                        break
                    except Exception as exc:
                        last_err = exc
                        if _is_daily_quota_error(exc):
                            self._gemini_daily_exhausted = True
                            if media_kind == "image" and self.openai_client is not None:
                                analysis_dict = self._inspect_image_with_openai(
                                    raw_bytes, mime_type, prompt_text, case_id
                                )
                                used_model = self.openai_vision_model
                                break
                            raise
                        if attempt < MAX_API_RETRIES and _is_retryable_error(exc):
                            time.sleep(_media_retry_delay(exc, attempt))
                            continue
                        raise

                assert analysis_dict is not None, f"Failed media inspection for {norm_path}: {last_err}"

            entry = {
                "media_path": norm_path,
                "model": used_model,
                "file_size_bytes": len(raw_bytes),
                "inspected_at_utc": datetime.now(timezone.utc).isoformat(),
                "analysis": analysis_dict,
            }
            with self._cache_lock:
                self._cache[norm_path] = entry
                self._save_cache_locked()
            return analysis_dict, False

    def get_cached_asset(self, media_path: str) -> Optional[dict[str, Any]]:
        """Return cached media analysis if already present in media_index.json (0 API calls)."""
        norm_path = media_path.replace("\\", "/").strip()
        with self._cache_lock:
            entry = self._cache.get(norm_path)
            return entry["analysis"] if entry else None

    def inspect_case_media(
        self,
        case_id: str,
        dossier: dict[str, Any],
        *,
        question: str = "",
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], str]:
        """Relevance-gated multimodal inspection with free disk-cache reuse.

        - Only triggers fresh VLM API calls when visual/video/creative/peer details can affect
          the decision (per decide_media_inspection).
        - Reuses already-cached entries from code/cache/media_index.json at 0 API cost whenever
          available for case ads.

        Returns:
            (media_by_ad_id, trace_log_entries, gating_reason)
        """
        should_inspect, target_ad_ids, gating_reason = decide_media_inspection(
            question or dossier.get("request", {}).get("question", ""), dossier
        )
        media_by_ad_id: dict[str, dict[str, Any]] = {}
        trace_entries: list[dict[str, Any]] = []
        seen_paths: dict[str, tuple[dict[str, Any], bool]] = {}

        for ad in dossier.get("ads_catalog", []):
            raw_mpath = (ad.get("media_path") or "").strip()
            if not raw_mpath:
                continue
            individual_paths = [
                p.strip().replace("\\", "/")
                for p in raw_mpath.splitlines()
                if p.strip()
            ]
            if not individual_paths:
                continue

            allow_api_call = should_inspect and (ad["ad_id"] in target_ad_ids)
            ad_assets: list[dict[str, Any]] = []
            for mpath in individual_paths:
                if mpath in seen_paths:
                    analysis, cache_hit = seen_paths[mpath]
                elif allow_api_call:
                    analysis, cache_hit = self.inspect_asset(
                        mpath, case_id=case_id, ad_context=ad
                    )
                    seen_paths[mpath] = (analysis, cache_hit)
                else:
                    cached = self.get_cached_asset(mpath)
                    if cached is None:
                        continue
                    analysis, cache_hit = cached, True
                    seen_paths[mpath] = (analysis, cache_hit)

                ad_assets.append({"media_path": mpath, **analysis})
                trace_entries.append(
                    {
                        "ad_id": ad["ad_id"],
                        "ad_source": ad.get("ad_source"),
                        "media_path": mpath,
                        "cache_hit": cache_hit,
                    }
                )

            if len(ad_assets) == 1:
                media_by_ad_id[ad["ad_id"]] = ad_assets[0]
            elif len(ad_assets) > 1:
                media_by_ad_id[ad["ad_id"]] = {
                    "carousel_asset_count": len(ad_assets),
                    "assets": ad_assets,
                }
        return media_by_ad_id, trace_entries, gating_reason
