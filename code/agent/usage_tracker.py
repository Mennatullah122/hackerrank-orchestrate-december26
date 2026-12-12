"""Thread-safe LLM/VLM token & cost tracker and usage_report.md generator."""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import (
    MODEL_PRICING_PER_1M,
    USAGE_REPORT_PATH,
    estimate_cost_usd,
    provider_for_model,
)


class UsageTracker:
    """Records per-call token and cost telemetry and renders evaluation/usage_report.md."""

    def __init__(self, log_path: Optional[Path] = None) -> None:
        self._lock = threading.Lock()
        self._log_path = log_path
        self._records: list[dict[str, Any]] = []
        if self._log_path and self._log_path.exists():
            self._load_existing()

    def _load_existing(self) -> None:
        assert self._log_path is not None
        with open(self._log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    self._records.append(json.loads(line))

    def record_call(
        self,
        *,
        case_id: str,
        stage: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        latency_s: float = 0.0,
        provider: Optional[str] = None,
    ) -> dict[str, Any]:
        resolved_provider = provider or provider_for_model(model)
        cost = estimate_cost_usd(
            model, input_tokens, output_tokens, cached_tokens=cached_tokens
        )
        rec = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "case_id": case_id,
            "stage": stage,
            "provider": resolved_provider,
            "model": model,
            "input_tokens": int(input_tokens),
            "output_tokens": int(output_tokens),
            "total_tokens": int(input_tokens) + int(output_tokens),
            "cached_tokens": int(cached_tokens),
            "latency_s": round(float(latency_s), 3),
            "estimated_cost_usd": round(cost, 8),
        }
        with self._lock:
            self._records.append(rec)
            if self._log_path:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self._log_path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def summary(self, num_requests: int) -> dict[str, Any]:
        with self._lock:
            records = list(self._records)

        by_model: dict[tuple[str, str], dict[str, Any]] = defaultdict(
            lambda: {
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
        )
        by_stage: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
        )

        total_calls = 0
        total_in = 0
        total_out = 0
        total_cached = 0
        total_cost = 0.0

        for r in records:
            mkey = (r["provider"], r["model"])
            m = by_model[mkey]
            m["calls"] += 1
            m["input_tokens"] += r["input_tokens"]
            m["output_tokens"] += r["output_tokens"]
            m["total_tokens"] += r["total_tokens"]
            m["cached_tokens"] += r.get("cached_tokens", 0)
            m["estimated_cost_usd"] += r["estimated_cost_usd"]

            s = by_stage[r["stage"]]
            s["calls"] += 1
            s["input_tokens"] += r["input_tokens"]
            s["output_tokens"] += r["output_tokens"]
            s["total_tokens"] += r["total_tokens"]
            s["estimated_cost_usd"] += r["estimated_cost_usd"]

            total_calls += 1
            total_in += r["input_tokens"]
            total_out += r["output_tokens"]
            total_cached += r.get("cached_tokens", 0)
            total_cost += r["estimated_cost_usd"]

        denom = max(num_requests, 1)
        total_tokens = total_in + total_out
        return {
            "num_requests": num_requests,
            "total_calls": total_calls,
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "total_tokens": total_tokens,
            "total_cached_tokens": total_cached,
            "avg_tokens_per_request": total_tokens / denom,
            "estimated_total_cost_usd": total_cost,
            "estimated_cost_per_request_usd": total_cost / denom,
            "by_model": by_model,
            "by_stage": by_stage,
        }

    def write_markdown_report(
        self,
        num_requests: int,
        output_path: Path = USAGE_REPORT_PATH,
        run_label: str = "Full Scored Run (500 requests)",
    ) -> Path:
        stats = self.summary(num_requests)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        lines = [
            "# Token Usage and Cost Analysis",
            "",
            f"- **Run:** {run_label}",
            f"- **Generated (UTC):** {generated_at}",
            f"- **Requests in Run:** {stats['num_requests']}",
            f"- **Total Model Calls:** {stats['total_calls']}",
            f"- **Total Input Tokens:** {stats['total_input_tokens']:,}",
            f"- **Total Output Tokens:** {stats['total_output_tokens']:,}",
            f"- **Total Tokens:** {stats['total_tokens']:,}",
            f"- **Average Tokens per Request:** {stats['avg_tokens_per_request']:,.1f}",
            f"- **Estimated Total Cost (USD):** ${stats['estimated_total_cost_usd']:.4f}",
            f"- **Estimated Cost per Request (USD):** ${stats['estimated_cost_per_request_usd']:.6f}",
            "",
            "## Breakdown by Provider & Model",
            "",
            "| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for (provider, model), m in sorted(stats["by_model"].items()):
            lines.append(
                f"| {provider} | `{model}` | {m['calls']:,} | {m['input_tokens']:,} | "
                f"{m['output_tokens']:,} | {m['total_tokens']:,} | ${m['estimated_cost_usd']:.4f} |"
            )
        lines.append(
            f"| **Total** | **All Models** | **{stats['total_calls']:,}** | "
            f"**{stats['total_input_tokens']:,}** | **{stats['total_output_tokens']:,}** | "
            f"**{stats['total_tokens']:,}** | **${stats['estimated_total_cost_usd']:.4f}** |"
        )

        lines.extend(
            [
                "",
                "## Breakdown by Pipeline Stage",
                "",
                "| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for stage, s in sorted(stats["by_stage"].items()):
            lines.append(
                f"| `{stage}` | {s['calls']:,} | {s['input_tokens']:,} | "
                f"{s['output_tokens']:,} | {s['total_tokens']:,} | ${s['estimated_cost_usd']:.4f} |"
            )

        lines.extend(
            [
                "",
                "## Pricing Assumptions (USD per 1M Tokens)",
                "",
                "| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        used_models = {model for (_, model) in stats["by_model"]}
        for model, rates in sorted(MODEL_PRICING_PER_1M.items()):
            if not used_models or model in used_models:
                c_rate = rates.get("cached_input", rates["input"])
                lines.append(
                    f"| `{model}` | ${rates['input']:.2f} | ${c_rate:.3f} | ${rates['output']:.2f} |"
                )
        lines.append("")

        with open(output_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines))
        return output_path
