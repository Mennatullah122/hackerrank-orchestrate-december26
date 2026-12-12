"""Per-case agent trace logger with resumable checkpoint support."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from agent.schemas import CampaignPlan
from config import TRACES_DIR


class TraceLogger:
    """Persists per-case traces (evidence, media, attempts, verification, final plan)."""

    def __init__(self, traces_dir: Path = TRACES_DIR) -> None:
        self.traces_dir = traces_dir
        self.traces_dir.mkdir(parents=True, exist_ok=True)

    def trace_path(self, case_id: str) -> Path:
        return self.traces_dir / f"{case_id}.json"

    def load_completed_plan(self, case_id: str) -> Optional[CampaignPlan]:
        """Return previously verified CampaignPlan for checkpoint resume, if present."""
        path = self.trace_path(case_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("status") == "completed" and data.get("final_plan"):
                return CampaignPlan.model_validate(data["final_plan"])
        except Exception:
            return None
        return None

    def load_trace(self, case_id: str) -> Optional[dict[str, Any]]:
        path = self.trace_path(case_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def save_trace(
        self,
        *,
        case_id: str,
        campaign_id: str,
        as_of: str,
        question: str,
        evidence_summary: dict[str, Any],
        media_inspected: list[dict[str, Any]],
        attempts: list[dict[str, Any]],
        final_plan: Optional[CampaignPlan],
        final_verification: dict[str, Any],
        duration_s: float,
        status: str = "completed",
    ) -> Path:
        payload = {
            "case_id": case_id,
            "campaign_id": campaign_id,
            "as_of": as_of,
            "question": question,
            "status": status,
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "duration_s": round(duration_s, 3),
            "evidence_summary": evidence_summary,
            "media_inspected": media_inspected,
            "attempts": attempts,
            "final_verification": final_verification,
            "final_plan": final_plan.model_dump() if final_plan is not None else None,
        }
        path = self.trace_path(case_id)
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        tmp_path.replace(path)
        return path
