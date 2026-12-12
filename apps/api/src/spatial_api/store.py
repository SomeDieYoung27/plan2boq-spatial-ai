"""Persistent AuditRun session & revision-scoped ReviewerDecision store (SQLite-backed)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

import numpy as np

from audit_engine.models import AuditFinding, AuditReport, ReviewerDecision
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import IfcIngestReport


def finding_fingerprint(project_id: str, f: AuditFinding) -> str:
    """Stable hash binding a reviewer decision to exact finding revision, values & evidence."""
    payload = "|".join(
        [
            project_id,
            f.design_revision,
            f.rule_id,
            f.rule_version,
            f.asset_id,
            f.finding_id,
            str(f.expected_value),
            str(f.observed_value),
            str(f.uncertainty_mm),
            f.disposition,
            ",".join(sorted(f.evidence_ids)),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class AuditRunRecord:
    run_id: str
    project_id: str
    design_revision: str
    allowed_offset_mm: float
    bundle: AuditInputBundle
    report: AuditReport
    point_cloud_xyz: Optional[np.ndarray] = None
    ingest_report: Optional[IfcIngestReport] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def finding_fingerprints(self) -> Dict[str, str]:
        return {f.finding_id: finding_fingerprint(self.project_id, f) for f in self.report.findings}


class AuditSessionStore:
    """SQLite-backed store isolating ReviewerDecisions by (run_id, design_revision, finding_fingerprint)."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._db_path = db_path or (Path(tempfile.gettempdir()) / "spatial_verification_sessions.sqlite3")
        self._runs: Dict[str, AuditRunRecord] = {}
        self._latest_run_by_project: Dict[str, str] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reviewer_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    design_revision TEXT NOT NULL,
                    finding_id TEXT NOT NULL,
                    finding_fingerprint TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    note TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_decisions_lookup
                ON reviewer_decisions (project_id, design_revision, finding_id, finding_fingerprint)
                """
            )

    def save_run(
        self,
        bundle: AuditInputBundle,
        report: AuditReport,
        allowed_offset_mm: float,
        point_cloud_xyz: Optional[np.ndarray] = None,
        ingest_report: Optional[IfcIngestReport] = None,
    ) -> AuditRunRecord:
        run_id = f"run-{uuid4().hex[:12]}"
        # Attach only decisions matching THIS exact project + revision + finding fingerprint!
        report.reviewer_decisions = self.matching_decisions_for_report(bundle.project_id, report)
        rec = AuditRunRecord(
            run_id=run_id,
            project_id=bundle.project_id,
            design_revision=report.design_revision,
            allowed_offset_mm=allowed_offset_mm,
            bundle=bundle,
            report=report,
            point_cloud_xyz=point_cloud_xyz,
            ingest_report=ingest_report,
        )
        self._runs[run_id] = rec
        self._latest_run_by_project[bundle.project_id] = run_id
        return rec

    def get_run(self, run_id: str) -> Optional[AuditRunRecord]:
        return self._runs.get(run_id)

    def latest_run_for_project(self, project_id: str) -> Optional[AuditRunRecord]:
        rid = self._latest_run_by_project.get(project_id)
        return self._runs.get(rid) if rid else None

    def record_decision_for_run(
        self,
        run_id: str,
        finding_id: str,
        reviewer_id: str,
        decision: str,
        note: str = "",
    ) -> ReviewerDecision:
        rec = self.get_run(run_id)
        if rec is None:
            raise KeyError(f"Unknown audit run_id: {run_id!r}")
        fps = rec.finding_fingerprints()
        if finding_id not in fps:
            raise ValueError(f"Finding {finding_id!r} does not belong to audit run {run_id!r}")

        dec = ReviewerDecision(
            finding_id=finding_id,
            reviewer_id=reviewer_id,
            decision=decision,  # type: ignore[arg-type]
            note=note,
            design_revision=rec.design_revision,
            run_id=run_id,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reviewer_decisions
                (run_id, project_id, design_revision, finding_id, finding_fingerprint,
                 reviewer_id, decision, note, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    rec.project_id,
                    rec.design_revision,
                    dec.finding_id,
                    fps[finding_id],
                    dec.reviewer_id,
                    dec.decision,
                    dec.note,
                    dec.timestamp.isoformat(),
                ),
            )
        rec.report.reviewer_decisions.append(dec)
        return dec

    def matching_decisions_for_report(
        self, project_id: str, report: AuditReport
    ) -> List[ReviewerDecision]:
        """Return only persisted decisions whose (project_id, design_revision, finding_id, fingerprint)
        match the exact current findings — never leaking old decisions onto changed revisions or values!
        """
        fps = {f.finding_id: finding_fingerprint(project_id, f) for f in report.findings}
        if not fps:
            return []
        out: List[ReviewerDecision] = []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, design_revision, finding_id, finding_fingerprint,
                       reviewer_id, decision, note, timestamp
                FROM reviewer_decisions
                WHERE project_id = ? AND design_revision = ?
                ORDER BY id ASC
                """,
                (project_id, report.design_revision),
            ).fetchall()
        for r in rows:
            if fps.get(r["finding_id"]) == r["finding_fingerprint"]:
                out.append(
                    ReviewerDecision(
                        finding_id=r["finding_id"],
                        reviewer_id=r["reviewer_id"],
                        decision=r["decision"],
                        note=r["note"],
                        design_revision=r["design_revision"],
                        run_id=r["run_id"],
                        timestamp=datetime.fromisoformat(r["timestamp"]),
                    )
                )
        return out

    def list_project_decision_history(self, project_id: str) -> List[ReviewerDecision]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, design_revision, finding_id, reviewer_id, decision, note, timestamp
                FROM reviewer_decisions
                WHERE project_id = ?
                ORDER BY id ASC
                """,
                (project_id,),
            ).fetchall()
        return [
            ReviewerDecision(
                finding_id=r["finding_id"],
                reviewer_id=r["reviewer_id"],
                decision=r["decision"],
                note=r["note"],
                design_revision=r["design_revision"],
                run_id=r["run_id"],
                timestamp=datetime.fromisoformat(r["timestamp"]),
            )
            for r in rows
        ]
