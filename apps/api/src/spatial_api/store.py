"""Persistent AuditRun session & run-scoped ReviewerDecision store (SQLite-backed).

Phase 1.2 guarantees:
- Both `audit_runs` (bundle, report, ingest metadata, tolerance, optional point cloud) AND
  `reviewer_decisions` are persisted in SQLite, so reopening the store or serving across
  multiple workers recovers runs and Excel exports cleanly.
- Decisions are strictly scoped to their `run_id` by default: a new run (especially one with
  changed design revision, rates, or financial impact) NEVER silently inherits an earlier
  run's approval. Historical decisions remain queryable via `list_project_decision_history`.
- `finding_fingerprint` hashes canonical inputs including unit, related assets, evidence IDs,
  and full `cost_impact` (amount, currency, rate_source, effective_date, basis).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import numpy as np

from audit_engine.mode_c import RULE_OBSERVABILITY_GATE
from audit_engine.models import AuditFinding, AuditReport, ReviewerDecision
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import IfcIngestReport


MAX_VERIFIED_REGISTRATION_RESIDUAL_MM = 10.0
VERIFIED_REGISTRATION_STATUSES = frozenset({"verified", "assumed_external"})


def evaluate_run_approval_eligibility(
    lidar_report: Optional[Dict[str, Any]],
    report: AuditReport,
    finding_id: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Shared server-side policy determining whether reviewer decisions may be persisted.

    Blocks sign-off whenever raw LiDAR registration is unverified/underdetermined/globally ambiguous
    or exceeds the 10.0 mm metrology quality limit, or when targeting a Mode C observability gate
    finding lacking verified measurement support.
    """
    if lidar_report is not None:
        status = str(lidar_report.get("registration_status") or "unknown")
        if status not in VERIFIED_REGISTRATION_STATUSES:
            return (
                False,
                f"Reviewer decisions are blocked because LiDAR registration status is '{status}' "
                "(diagnostic preview only).",
            )
        rmse = lidar_report.get("registration_rmse_mm")
        if rmse is None or float(rmse) > MAX_VERIFIED_REGISTRATION_RESIDUAL_MM:
            return (
                False,
                f"Reviewer decisions are blocked because LiDAR registration residual "
                f"({rmse} mm) exceeds the {MAX_VERIFIED_REGISTRATION_RESIDUAL_MM:.1f} mm quality limit.",
            )
    if finding_id is not None:
        target = next((f for f in report.findings if f.finding_id == finding_id), None)
        if target is not None and target.mode == "mode_c" and target.rule_id == RULE_OBSERVABILITY_GATE:
            return (
                False,
                "Reviewer decisions are blocked on Mode C observability gate findings lacking "
                "verified registration or metrology support.",
            )
    return True, None


def finding_fingerprint(project_id: str, f: AuditFinding) -> str:
    """Stable hash binding a reviewer decision to exact finding revision, values, evidence & cost."""
    cost_str = (
        "|".join(
            [
                str(f.cost_impact.amount),
                f.cost_impact.currency,
                f.cost_impact.rate_source,
                str(f.cost_impact.effective_date),
                f.cost_impact.basis,
            ]
        )
        if f.cost_impact is not None
        else "NO_COST"
    )
    payload = "|".join(
        [
            project_id,
            f.design_revision,
            f.rule_id,
            f.rule_version,
            f.asset_id,
            ",".join(sorted(f.related_asset_ids)),
            f.finding_id,
            str(f.expected_value),
            str(f.observed_value),
            f.unit,
            str(f.uncertainty_mm),
            f.disposition,
            ",".join(sorted(f.evidence_ids)),
            cost_str,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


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
    lidar_report: Optional[Dict[str, Any]] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def finding_fingerprints(self) -> Dict[str, str]:
        return {f.finding_id: finding_fingerprint(self.project_id, f) for f in self.report.findings}


class AuditSessionStore:
    """SQLite-backed store persisting both AuditRuns and run-scoped ReviewerDecisions."""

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
                CREATE TABLE IF NOT EXISTS audit_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL UNIQUE,
                    project_id TEXT NOT NULL,
                    design_revision TEXT NOT NULL,
                    allowed_offset_mm REAL NOT NULL,
                    bundle_json TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    ingest_report_json TEXT,
                    lidar_report_json TEXT,
                    point_cloud_json TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            # Safe schema upgrade for any existing SQLite DB created prior to Phase 2A.1
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(audit_runs)").fetchall()}
            if "lidar_report_json" not in cols:
                conn.execute("ALTER TABLE audit_runs ADD COLUMN lidar_report_json TEXT")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_runs_project
                ON audit_runs (project_id, id DESC)
                """
            )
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
                ON reviewer_decisions (run_id, project_id, design_revision, finding_id, finding_fingerprint)
                """
            )

    def _deserialize_run_row(self, row: sqlite3.Row) -> AuditRunRecord:
        bundle = AuditInputBundle.model_validate_json(row["bundle_json"])
        report = AuditReport.model_validate_json(row["report_json"])
        ingest_report = (
            IfcIngestReport.model_validate_json(row["ingest_report_json"])
            if row["ingest_report_json"]
            else None
        )
        lidar_report = (
            json.loads(row["lidar_report_json"])
            if "lidar_report_json" in row.keys() and row["lidar_report_json"]
            else None
        )
        point_cloud_xyz = None
        if row["point_cloud_json"]:
            arr = np.asarray(json.loads(row["point_cloud_json"]), dtype=np.float64)
            if arr.ndim == 2 and arr.shape[1] == 3:
                point_cloud_xyz = arr
        # Refresh run-scoped decisions directly from SQLite so multi-worker reads stay consistent
        report.reviewer_decisions = self.decisions_for_run(row["run_id"], bundle.project_id, report)
        return AuditRunRecord(
            run_id=row["run_id"],
            project_id=row["project_id"],
            design_revision=row["design_revision"],
            allowed_offset_mm=float(row["allowed_offset_mm"]),
            bundle=bundle,
            report=report,
            point_cloud_xyz=point_cloud_xyz,
            ingest_report=ingest_report,
            lidar_report=lidar_report,
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def save_run(
        self,
        bundle: AuditInputBundle,
        report: AuditReport,
        allowed_offset_mm: float,
        point_cloud_xyz: Optional[np.ndarray] = None,
        ingest_report: Optional[IfcIngestReport] = None,
        lidar_report: Optional[Dict[str, Any]] = None,
    ) -> AuditRunRecord:
        run_id = f"run-{uuid4().hex[:12]}"
        # Fresh runs start with zero inherited sign-offs (decisions are strictly run-scoped!)
        report.reviewer_decisions = []
        created_at = datetime.now(timezone.utc)
        rec = AuditRunRecord(
            run_id=run_id,
            project_id=bundle.project_id,
            design_revision=report.design_revision,
            allowed_offset_mm=allowed_offset_mm,
            bundle=bundle,
            report=report,
            point_cloud_xyz=point_cloud_xyz,
            ingest_report=ingest_report,
            lidar_report=lidar_report,
            created_at=created_at,
        )
        pc_json = (
            json.dumps(np.asarray(point_cloud_xyz, dtype=np.float64).tolist())
            if point_cloud_xyz is not None
            else None
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_runs
                (run_id, project_id, design_revision, allowed_offset_mm,
                 bundle_json, report_json, ingest_report_json, lidar_report_json, point_cloud_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    bundle.project_id,
                    report.design_revision,
                    float(allowed_offset_mm),
                    bundle.model_dump_json(),
                    report.model_dump_json(),
                    ingest_report.model_dump_json() if ingest_report is not None else None,
                    json.dumps(lidar_report) if lidar_report is not None else None,
                    pc_json,
                    created_at.isoformat(),
                ),
            )
        self._runs[run_id] = rec
        self._latest_run_by_project[bundle.project_id] = run_id
        return rec

    def get_run(self, run_id: str) -> Optional[AuditRunRecord]:
        cached = self._runs.get(run_id)
        if cached is not None:
            cached.report.reviewer_decisions = self.decisions_for_run(
                run_id, cached.project_id, cached.report
            )
            return cached
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM audit_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        rec = self._deserialize_run_row(row)
        self._runs[run_id] = rec
        return rec

    def latest_run_for_project(self, project_id: str) -> Optional[AuditRunRecord]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM audit_runs
                WHERE project_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (project_id,),
            ).fetchone()
        if row is None:
            return None
        rec = self._deserialize_run_row(row)
        self._runs[rec.run_id] = rec
        self._latest_run_by_project[project_id] = rec.run_id
        return rec

    def count_runs_for_project(self, project_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM audit_runs WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def record_decision_for_sole_project_run(
        self,
        project_id: str,
        finding_id: str,
        reviewer_id: str,
        decision: str,
        note: str = "",
    ) -> ReviewerDecision:
        """Atomically verify that `project_id` has exactly ONE audit run and attach the decision
        to that exact pinned run inside one SQLite `BEGIN IMMEDIATE` write transaction.

        Prevents the TOCTOU race where a concurrent writer inserts a second run between counting
        runs and selecting the latest run.
        """
        conn = sqlite3.connect(str(self._db_path), isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM audit_runs WHERE project_id = ? ORDER BY id ASC LIMIT 2",
                (project_id,),
            ).fetchall()
            if len(rows) == 0:
                conn.execute("ROLLBACK")
                raise KeyError(f"No audit run recorded for project {project_id!r}")
            if len(rows) > 1:
                conn.execute("ROLLBACK")
                raise RuntimeError(
                    f"Project {project_id!r} has multiple audit runs; specify explicit run_id or use "
                    "POST /api/v1/runs/{run_id}/decisions to avoid approving an unseen revision or price."
                )
            row = rows[0]
            rec = self._deserialize_run_row(row)
            matching = [f for f in rec.report.findings if f.finding_id == finding_id]
            if len(matching) > 1:
                conn.execute("ROLLBACK")
                raise ValueError(
                    f"Ambiguous finding_id {finding_id!r} appears {len(matching)} times in run {rec.run_id!r}"
                )
            fps = rec.finding_fingerprints()
            if finding_id not in fps:
                conn.execute("ROLLBACK")
                raise ValueError(f"Finding {finding_id!r} does not belong to audit run {rec.run_id!r}")
            eligible, block_reason = evaluate_run_approval_eligibility(
                rec.lidar_report, rec.report, finding_id=finding_id
            )
            if not eligible:
                conn.execute("ROLLBACK")
                raise PermissionError(block_reason or "Reviewer decisions are blocked for this audit run.")

            dec = ReviewerDecision(
                finding_id=finding_id,
                reviewer_id=reviewer_id,
                decision=decision,  # type: ignore[arg-type]
                note=note,
                design_revision=rec.design_revision,
                run_id=rec.run_id,
            )
            conn.execute(
                """
                INSERT INTO reviewer_decisions
                (run_id, project_id, design_revision, finding_id, finding_fingerprint,
                 reviewer_id, decision, note, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.run_id,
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
            conn.execute(
                "UPDATE audit_runs SET report_json = ? WHERE run_id = ?",
                (rec.report.model_dump_json(), rec.run_id),
            )
            conn.execute("COMMIT")
            self._runs[rec.run_id] = rec
            return dec
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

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
        matching = [f for f in rec.report.findings if f.finding_id == finding_id]
        if len(matching) > 1:
            raise ValueError(
                f"Ambiguous finding_id {finding_id!r} appears {len(matching)} times in run {run_id!r}"
            )
        fps = rec.finding_fingerprints()
        if finding_id not in fps:
            raise ValueError(f"Finding {finding_id!r} does not belong to audit run {run_id!r}")
        eligible, block_reason = evaluate_run_approval_eligibility(
            rec.lidar_report, rec.report, finding_id=finding_id
        )
        if not eligible:
            raise PermissionError(block_reason or "Reviewer decisions are blocked for this audit run.")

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
            conn.execute(
                "UPDATE audit_runs SET report_json = ? WHERE run_id = ?",
                (rec.report.model_dump_json(), run_id),
            )
        return dec

    def decisions_for_run(
        self, run_id: str, project_id: str, report: AuditReport
    ) -> List[ReviewerDecision]:
        """Return only decisions explicitly recorded against THIS `run_id` and exact finding fingerprint."""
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
                WHERE run_id = ? AND project_id = ? AND design_revision = ?
                ORDER BY id ASC
                """,
                (run_id, project_id, report.design_revision),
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

    def matching_decisions_for_report(
        self, project_id: str, report: AuditReport, run_id: Optional[str] = None
    ) -> List[ReviewerDecision]:
        """Compatibility helper: returns run-scoped decisions if `run_id` is given, else empty list
        (preventing unconfirmed cross-run financial sign-off carry-forward)."""
        if run_id is None:
            return []
        return self.decisions_for_run(run_id, project_id, report)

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
