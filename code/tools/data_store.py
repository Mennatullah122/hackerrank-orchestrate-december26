"""Read-only SQLite, CSV, and campaign brief data store with strict as_of cutoffs."""

from __future__ import annotations

import csv
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from config import BRIEFS_DIR, DATASET_DIR, SQLITE_FILES


@dataclass(frozen=True)
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: Optional[float]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "campaign_id": self.campaign_id,
            "question": self.question,
            "as_of": self.as_of,
            "decision_deadline": self.decision_deadline,
            "budget_usd": self.budget_usd,
            "objective": self.objective,
            "success_event": self.success_event,
            "outcome_value_usd": self.outcome_value_usd,
            "incentive_cost_usd": self.incentive_cost_usd,
            "secondary_metric": self.secondary_metric,
            "secondary_operator": self.secondary_operator,
            "secondary_limit_pct": self.secondary_limit_pct,
        }


def _parse_optional_float(val: str) -> Optional[float]:
    val = (val or "").strip()
    return float(val) if val != "" else None


def load_requests(sample: bool = False) -> list[MarketingRequest]:
    """Load either the 37 sample requests or the 500 scored requests."""
    filename = "sample_marketing_requests.csv" if sample else "marketing_requests.csv"
    path = DATASET_DIR / filename
    requests: list[MarketingRequest] = []
    with open(path, "r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            requests.append(
                MarketingRequest(
                    case_id=row["case_id"].strip(),
                    campaign_id=row["campaign_id"].strip(),
                    question=row["question"].strip(),
                    as_of=row["as_of"].strip(),
                    decision_deadline=row["decision_deadline"].strip(),
                    budget_usd=float(row["budget_usd"]),
                    objective=row["objective"].strip(),
                    success_event=row["success_event"].strip(),
                    outcome_value_usd=_parse_optional_float(row.get("outcome_value_usd", "")),
                    incentive_cost_usd=_parse_optional_float(row.get("incentive_cost_usd", "")),
                    secondary_metric=row["secondary_metric"].strip(),
                    secondary_operator=row["secondary_operator"].strip(),
                    secondary_limit_pct=float(row["secondary_limit_pct"]),
                )
            )
    return requests


class DataStore:
    """Thread-safe, strictly read-only accessor for all dataset SQLite DBs and briefs."""

    def __init__(self, dataset_dir: Path = DATASET_DIR) -> None:
        self.dataset_dir = dataset_dir
        self._local = threading.local()
        self._briefs_by_campaign = self._index_campaign_briefs()

    def _index_campaign_briefs(self) -> dict[str, dict[str, str]]:
        briefs: dict[str, dict[str, str]] = {}
        briefs_dir = self.dataset_dir / "campaign_briefs"
        cid_rx = re.compile(r"\bcampaign_\d+\b")
        for md_path in sorted(briefs_dir.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            match = cid_rx.search(text)
            if match:
                cid = match.group(0)
                briefs[cid] = {
                    "campaign_id": cid,
                    "filename": md_path.name,
                    "path": str(md_path),
                    "content": text,
                }
        return briefs

    def _conn(self, db_key: str) -> sqlite3.Connection:
        conns: dict[str, sqlite3.Connection] = getattr(self._local, "conns", None)
        if conns is None:
            conns = {}
            self._local.conns = conns
        if db_key not in conns:
            db_path = (self.dataset_dir / f"{db_key}.sqlite").resolve()
            uri = f"file:{db_path.as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conns[db_key] = conn
        return conns[db_key]

    def close(self) -> None:
        conns: Optional[dict[str, sqlite3.Connection]] = getattr(self._local, "conns", None)
        if conns:
            for c in conns.values():
                c.close()
            conns.clear()

    def get_campaign_brief(self, campaign_id: str) -> dict[str, str]:
        return self._briefs_by_campaign.get(
            campaign_id,
            {"campaign_id": campaign_id, "filename": "", "path": "", "content": ""},
        )

    def get_case_scopes(self, case_id: str) -> list[dict[str, Any]]:
        rows = self._conn("case_scopes").execute(
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id",
            (case_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_scopes_by_ids(self, scope_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not scope_ids:
            return {}
        placeholders = ",".join("?" for _ in scope_ids)
        rows = self._conn("case_scopes").execute(
            f"SELECT * FROM case_scopes WHERE scope_id IN ({placeholders})",
            scope_ids,
        ).fetchall()
        return {r["scope_id"]: dict(r) for r in rows}

    def get_campaign_ads(self, campaign_id: str) -> list[dict[str, Any]]:
        rows = self._conn("ads").execute(
            "SELECT * FROM ads WHERE campaign_id = ? ORDER BY ad_source, ad_id",
            (campaign_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_ads_by_ids(self, ad_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not ad_ids:
            return {}
        placeholders = ",".join("?" for _ in ad_ids)
        rows = self._conn("ads").execute(
            f"SELECT * FROM ads WHERE ad_id IN ({placeholders})",
            ad_ids,
        ).fetchall()
        return {r["ad_id"]: dict(r) for r in rows}

    def get_deliveries_for_scopes(
        self, scope_ids: list[str], as_of: str
    ) -> list[dict[str, Any]]:
        """Retrieve deliveries in given scopes strictly on or before as_of."""
        if not scope_ids:
            return []
        placeholders = ",".join("?" for _ in scope_ids)
        rows = self._conn("delivery_report").execute(
            f"""
            SELECT * FROM delivery_report
            WHERE scope_id IN ({placeholders})
              AND delivery_date <= ?
            ORDER BY scope_id, ad_id, delivery_date, delivery_id
            """,
            [*scope_ids, as_of],
        ).fetchall()
        return [dict(r) for r in rows]

    def get_peer_deliveries(
        self, peer_ad_ids: list[str], as_of: str
    ) -> list[dict[str, Any]]:
        """Retrieve peer ad deliveries strictly on or before as_of."""
        if not peer_ad_ids:
            return []
        placeholders = ",".join("?" for _ in peer_ad_ids)
        rows = self._conn("delivery_report").execute(
            f"""
            SELECT * FROM delivery_report
            WHERE ad_id IN ({placeholders})
              AND delivery_date <= ?
            ORDER BY ad_id, delivery_date, delivery_id
            """,
            [*peer_ad_ids, as_of],
        ).fetchall()
        return [dict(r) for r in rows]

    def get_outcome_reports(
        self, delivery_ids: list[str], as_of: str
    ) -> dict[str, dict[str, Any]]:
        """Retrieve outcome_reports strictly with reported_on <= as_of.

        Returns:
            {
                "latest_by_delivery_event": {(delivery_id, event): row_dict},
                "all_visible": [row_dict, ...],
            }
        """
        if not delivery_ids:
            return {"latest_by_delivery_event": {}, "all_visible": []}
        placeholders = ",".join("?" for _ in delivery_ids)
        rows = self._conn("outcome_reports").execute(
            f"""
            SELECT * FROM outcome_reports
            WHERE delivery_id IN ({placeholders})
              AND reported_on <= ?
            ORDER BY delivery_id, event, reported_on ASC, report_id ASC
            """,
            [*delivery_ids, as_of],
        ).fetchall()
        all_visible = [dict(r) for r in rows]
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for row in all_visible:
            key = (row["delivery_id"], row["event"])
            latest[key] = row  # ordered ASC by (reported_on, report_id) -> latest wins
        return {"latest_by_delivery_event": latest, "all_visible": all_visible}

    def get_secondary_reports(
        self, delivery_ids: list[str], as_of: str
    ) -> dict[str, dict[str, Any]]:
        """Retrieve secondary_reports strictly with reported_on <= as_of."""
        if not delivery_ids:
            return {"latest_by_delivery_metric": {}, "all_visible": []}
        placeholders = ",".join("?" for _ in delivery_ids)
        rows = self._conn("secondary_reports").execute(
            f"""
            SELECT * FROM secondary_reports
            WHERE delivery_id IN ({placeholders})
              AND reported_on <= ?
            ORDER BY delivery_id, metric, reported_on ASC, report_id ASC
            """,
            [*delivery_ids, as_of],
        ).fetchall()
        all_visible = [dict(r) for r in rows]
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for row in all_visible:
            key = (row["delivery_id"], row["metric"])
            latest[key] = row
        return {"latest_by_delivery_metric": latest, "all_visible": all_visible}

    def get_ad_limits(
        self, scope_ids: list[str], as_of: str
    ) -> dict[str, Any]:
        """Retrieve ad_limits strictly with reported_on <= as_of.

        Distinguishes:
        - active_by_scope_ad: latest limit with effective_on <= as_of (active today)
        - upcoming_by_scope_ad: limits reported by as_of with effective_on > as_of
        - all_visible: all rows with reported_on <= as_of
        """
        if not scope_ids:
            return {
                "active_by_scope_ad": {},
                "upcoming_by_scope_ad": {},
                "all_visible": [],
            }
        placeholders = ",".join("?" for _ in scope_ids)
        rows = self._conn("ad_limits").execute(
            f"""
            SELECT * FROM ad_limits
            WHERE scope_id IN ({placeholders})
              AND reported_on <= ?
            ORDER BY scope_id, ad_id, effective_on ASC, reported_on ASC, limit_id ASC
            """,
            [*scope_ids, as_of],
        ).fetchall()
        all_visible = [dict(r) for r in rows]
        active: dict[tuple[str, str], dict[str, Any]] = {}
        upcoming: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in all_visible:
            key = (row["scope_id"], row["ad_id"])
            if row["effective_on"] <= as_of:
                active[key] = row  # latest effective_on <= as_of wins
            else:
                upcoming.setdefault(key, []).append(row)
        return {
            "active_by_scope_ad": active,
            "upcoming_by_scope_ad": upcoming,
            "all_visible": all_visible,
        }

    def get_ab_tests(
        self, delivery_ids: list[str], as_of: str
    ) -> list[dict[str, Any]]:
        """Retrieve ab_tests rows linked to delivery_ids strictly with reported_on <= as_of."""
        if not delivery_ids:
            return []
        placeholders = ",".join("?" for _ in delivery_ids)
        comp_rows = self._conn("ab_tests").execute(
            f"""
            SELECT DISTINCT comparison_id FROM ab_tests
            WHERE delivery_id IN ({placeholders})
              AND reported_on <= ?
            ORDER BY comparison_id
            """,
            [*delivery_ids, as_of],
        ).fetchall()
        comp_ids = [r["comparison_id"] for r in comp_rows]
        if not comp_ids:
            return []
        c_ph = ",".join("?" for _ in comp_ids)
        rows = self._conn("ab_tests").execute(
            f"""
            SELECT * FROM ab_tests
            WHERE comparison_id IN ({c_ph})
              AND reported_on <= ?
            ORDER BY comparison_id, arm_id, delivery_id
            """,
            [*comp_ids, as_of],
        ).fetchall()
        return [dict(r) for r in rows]

    def get_video_segment_metrics(
        self, delivery_ids: list[str], as_of: str
    ) -> list[dict[str, Any]]:
        """Retrieve video_segment_metrics strictly with reported_on <= as_of."""
        if not delivery_ids:
            return []
        placeholders = ",".join("?" for _ in delivery_ids)
        rows = self._conn("video_segment_metrics").execute(
            f"""
            SELECT * FROM video_segment_metrics
            WHERE delivery_id IN ({placeholders})
              AND reported_on <= ?
            ORDER BY delivery_id, segment_start_ms ASC, segment_end_ms ASC
            """,
            [*delivery_ids, as_of],
        ).fetchall()
        return [dict(r) for r in rows]

    def build_raw_case_bundle(self, request: MarketingRequest) -> dict[str, Any]:
        """Retrieve all as_of-valid raw records for a single MarketingRequest."""
        brief = self.get_campaign_brief(request.campaign_id)
        case_scopes = self.get_case_scopes(request.case_id)
        scope_ids = [s["scope_id"] for s in case_scopes]

        campaign_ads = self.get_campaign_ads(request.campaign_id)
        ads_by_id = {a["ad_id"]: a for a in campaign_ads}
        peer_ad_ids = [a["ad_id"] for a in campaign_ads if a["ad_source"] == "peer"]

        client_deliveries = self.get_deliveries_for_scopes(scope_ids, request.as_of)
        peer_deliveries = self.get_peer_deliveries(peer_ad_ids, request.as_of)

        # Ensure any ad_id seen in deliveries is loaded in ads_by_id
        missing_ad_ids = [
            d["ad_id"]
            for d in (client_deliveries + peer_deliveries)
            if d["ad_id"] not in ads_by_id
        ]
        if missing_ad_ids:
            ads_by_id.update(self.get_ads_by_ids(list(set(missing_ad_ids))))

        # Load peer scopes referenced by peer_deliveries
        peer_scope_ids = sorted(
            {d["scope_id"] for d in peer_deliveries if d["scope_id"] not in scope_ids}
        )
        peer_scopes = self.get_scopes_by_ids(peer_scope_ids)
        scopes_by_id = {s["scope_id"]: s for s in case_scopes}
        scopes_by_id.update(peer_scopes)

        all_delivery_ids = sorted(
            {d["delivery_id"] for d in (client_deliveries + peer_deliveries)}
        )
        client_delivery_ids = [d["delivery_id"] for d in client_deliveries]

        outcomes = self.get_outcome_reports(all_delivery_ids, request.as_of)
        secondaries = self.get_secondary_reports(all_delivery_ids, request.as_of)
        ad_limits = self.get_ad_limits(scope_ids, request.as_of)
        ab_tests = self.get_ab_tests(client_delivery_ids, request.as_of)
        video_segments = self.get_video_segment_metrics(all_delivery_ids, request.as_of)

        # Collect every valid source_id visible on or before as_of
        valid_source_ids: set[str] = {request.case_id, request.campaign_id}
        if brief.get("filename"):
            valid_source_ids.add(brief["filename"])
        valid_source_ids.update(scopes_by_id.keys())
        valid_source_ids.update(ads_by_id.keys())
        valid_source_ids.update(all_delivery_ids)
        valid_source_ids.update(r["report_id"] for r in outcomes["all_visible"])
        valid_source_ids.update(r["report_id"] for r in secondaries["all_visible"])
        valid_source_ids.update(r["limit_id"] for r in ad_limits["all_visible"])
        valid_source_ids.update(r["comparison_id"] for r in ab_tests)
        valid_source_ids.update(r["arm_id"] for r in ab_tests)
        valid_source_ids.update(r["segment_report_id"] for r in video_segments)

        return {
            "request": request.to_dict(),
            "brief": brief,
            "case_scopes": case_scopes,
            "peer_scopes": list(peer_scopes.values()),
            "scopes_by_id": scopes_by_id,
            "ads_by_id": ads_by_id,
            "client_deliveries": client_deliveries,
            "peer_deliveries": peer_deliveries,
            "outcomes": outcomes,
            "secondaries": secondaries,
            "ad_limits": ad_limits,
            "ab_tests": ab_tests,
            "video_segments": video_segments,
            "valid_source_ids": sorted(valid_source_ids),
        }
