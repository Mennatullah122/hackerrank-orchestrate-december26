"""Central configuration for the HackerRank Orchestrate Dec 2026 campaign agent."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
DATASET_DIR = REPO_ROOT / "dataset"
MEDIA_DIR = DATASET_DIR / "media"
BRIEFS_DIR = DATASET_DIR / "campaign_briefs"

CACHE_DIR = CODE_DIR / "cache"
MEDIA_CACHE_PATH = CACHE_DIR / "media_index.json"
TRACES_DIR = CODE_DIR / "traces"
SAMPLE_TRACES_DIR = CODE_DIR / "traces_sample"
EVAL_DIR = CODE_DIR / "evaluation"

OUTPUT_CSV_PATH = REPO_ROOT / "output.csv"
SAMPLE_OUTPUT_CSV_PATH = CODE_DIR / "sample_predictions.csv"
USAGE_REPORT_PATH = EVAL_DIR / "usage_report.md"
EVALUATION_REPORT_PATH = EVAL_DIR / "evaluation.md"

# Load .env from repo root (and fallback code/.env) without overriding real env vars
load_dotenv(REPO_ROOT / ".env", override=False)
load_dotenv(CODE_DIR / ".env", override=False)

# Model configuration
PROVIDER_NAME = "Google Gemini (google-genai)"
REASONING_MODEL = os.getenv("GEMINI_REASONING_MODEL", "gemini-3.5-flash-lite")
VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
EVAL_MODEL = os.getenv("GEMINI_EVAL_MODEL", "gemini-3.5-flash-lite")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Execution, retry, and concurrency defaults
REASONING_THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "1024"))
VISION_THINKING_BUDGET = int(os.getenv("GEMINI_VISION_THINKING_BUDGET", "512"))
MAX_API_RETRIES = int(os.getenv("MAX_API_RETRIES", "6"))
BASE_BACKOFF_SECONDS = float(os.getenv("BASE_BACKOFF_SECONDS", "2.0"))
MAX_BACKOFF_SECONDS = float(os.getenv("MAX_BACKOFF_SECONDS", "60.0"))
MAX_VERIFIER_RETRIES = int(os.getenv("MAX_VERIFIER_RETRIES", "2"))
MAX_WORKERS = int(os.getenv("MAX_WORKERS", "6"))

# Estimated pricing (USD per 1M tokens) — Gemini API paid tier rates
# Reference: https://ai.google.dev/gemini-api/docs/pricing
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "gemini-3.5-flash": {"input": 0.30, "output": 2.50},
    "gemini-3.5-flash-lite": {"input": 0.10, "output": 0.40},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
}

OUTPUT_CSV_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

SQLITE_FILES = {
    "ads": DATASET_DIR / "ads.sqlite",
    "case_scopes": DATASET_DIR / "case_scopes.sqlite",
    "delivery_report": DATASET_DIR / "delivery_report.sqlite",
    "outcome_reports": DATASET_DIR / "outcome_reports.sqlite",
    "secondary_reports": DATASET_DIR / "secondary_reports.sqlite",
    "ad_limits": DATASET_DIR / "ad_limits.sqlite",
    "ab_tests": DATASET_DIR / "ab_tests.sqlite",
    "video_segment_metrics": DATASET_DIR / "video_segment_metrics.sqlite",
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute estimated USD cost for a Gemini API call."""
    rates = MODEL_PRICING_PER_1M.get(model, MODEL_PRICING_PER_1M["gemini-2.5-flash"])
    return (input_tokens * rates["input"] + output_tokens * rates["output"]) / 1_000_000.0
