import { useState } from "react";
import type {
  AuditFinding,
  AuditRunPayload,
  ReviewerDecision,
} from "../types/spatial";

interface Props {
  payload: AuditRunPayload | null;
  allowedOffsetMm: number;
  pendingRerun?: boolean;
  onChangeTolerance: (val: number) => void;
  selectedFindingRef: { findingId: string; index: number } | null;
  onSelectFinding: (finding: AuditFinding, index: number) => void;
  onRecordDecision: (findingId: string, decision: "accepted" | "overridden" | "dismissed") => void;
}

function UncertaintyBar({
  observed,
  uncertainty,
  limit,
  disposition,
}: {
  observed: number;
  uncertainty: number;
  limit: number;
  disposition: string;
}) {
  const maxScale = Math.max(limit * 2, observed + uncertainty + 4, 30);
  const lo = Math.max(0, observed - uncertainty);
  const hi = observed + uncertainty;
  const leftPct = (lo / maxScale) * 100;
  const widthPct = Math.max(2, ((hi - lo) / maxScale) * 100);
  const limitPct = (limit / maxScale) * 100;
  const color =
    disposition === "pass" ? "#10B981" : disposition === "review" ? "#F59E0B" : "#EF4444";

  return (
    <div>
      <div
        className="mono"
        style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "#8A94A6", marginTop: 6 }}
      >
        <span>
          {observed.toFixed(1)} ± {uncertainty.toFixed(1)} mm [{lo.toFixed(1)}, {hi.toFixed(1)}]
        </span>
        <span>Limit: {limit.toFixed(0)} mm</span>
      </div>
      <div className="interval-track">
        <div
          className="interval-bar"
          style={{ left: `${leftPct}%`, width: `${widthPct}%`, background: color }}
        />
        <div className="interval-limit" style={{ left: `${limitPct}%` }} />
      </div>
    </div>
  );
}

export function AuditPanel({
  payload,
  allowedOffsetMm,
  pendingRerun = false,
  onChangeTolerance,
  selectedFindingRef,
  onSelectFinding,
  onRecordDecision,
}: Props) {
  const [modeFilter, setModeFilter] = useState<string>("all");

  if (!payload) {
    return (
      <aside className="sidebar">
        <div className="sidebar-section" style={{ color: "#8A94A6", fontSize: 13 }}>
          Load the Mechanical Room Demo or upload an IFC4 audit package to inspect deterministic verification findings.
        </div>
      </aside>
    );
  }

  const report = payload.audit_report;
  const uncheckedAssets = payload.scene.assets.filter((a) => a.verdict === "unchecked").length;

  const counts = {
    fail: report.findings.filter((f) => f.disposition === "fail").length,
    review: report.findings.filter((f) => f.disposition === "review").length,
    pass: report.findings.filter((f) => f.disposition === "pass").length,
  };

  const findingIdCounts = new Map<string, number>();
  for (const f of report.findings) {
    findingIdCounts.set(f.finding_id, (findingIdCounts.get(f.finding_id) ?? 0) + 1);
  }
  const duplicateFindingIds = new Set(
    Array.from(findingIdCounts.entries())
      .filter(([, count]) => count > 1)
      .map(([id]) => id)
  );

  const decisionsByFinding = new Map<string, ReviewerDecision>();
  for (const d of report.reviewer_decisions) {
    decisionsByFinding.set(d.finding_id, d);
  }

  const visibleFindings = report.findings
    .map((f, originalIndex) => ({ f, originalIndex }))
    .filter(({ f }) => modeFilter === "all" || f.mode === modeFilter);

  const hasPendingToleranceDraft =
    pendingRerun || allowedOffsetMm !== payload.allowed_offset_mm;
  const isDiagnosticUnverifiedScan = Boolean(
    payload.lidar_report &&
      payload.lidar_report.registration_status !== "verified" &&
      payload.lidar_report.registration_status !== "assumed_external"
  );

  return (
    <aside className="sidebar">
      <div className="sidebar-section">
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6 }}>
          <div className="stat-card">
            <div className="stat-label">Fail</div>
            <div className="stat-val mono" style={{ color: "#EF4444", fontSize: 17 }}>
              {counts.fail}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Review</div>
            <div className="stat-val mono" style={{ color: "#F59E0B", fontSize: 17 }}>
              {counts.review}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Pass</div>
            <div className="stat-val mono" style={{ color: "#10B981", fontSize: 17 }}>
              {counts.pass}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Unchecked</div>
            <div className="stat-val mono" style={{ color: "#94A3B8", fontSize: 17 }}>
              {uncheckedAssets}
            </div>
          </div>
        </div>

        <div style={{ marginTop: 10 }}>
          <div
            className="mono"
            style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "#8A94A6" }}
          >
            <span>Allowed Pipe Lateral Tolerance</span>
            <strong style={{ color: payload.has_observations ? "#F3F5F8" : "#64748B" }}>
              {payload.has_observations
                ? hasPendingToleranceDraft
                  ? `${payload.allowed_offset_mm} mm (pending ${allowedOffsetMm} mm)`
                  : `${payload.allowed_offset_mm} mm`
                : "No Scan Attached"}
            </strong>
          </div>
          <input
            type="range"
            min={5}
            max={30}
            step={1}
            value={allowedOffsetMm}
            disabled={!payload.has_observations}
            onChange={(e) => onChangeTolerance(Number(e.target.value))}
            style={{ width: "100%", marginTop: 4, opacity: payload.has_observations ? 1 : 0.4 }}
          />
        </div>

        {payload.ingest_report &&
          (payload.ingest_report.skipped_elements.length > 0 ||
            payload.ingest_report.validation_errors.length > 0) && (
            <div
              className="mono"
              style={{
                marginTop: 8,
                padding: "6px 8px",
                fontSize: 10,
                background: "rgba(245, 158, 11, 0.12)",
                border: "1px solid rgba(245, 158, 11, 0.35)",
                borderRadius: 6,
                color: "#FCD34D",
              }}
            >
              IFC Ingest ({payload.ingest_report.source_file}): {payload.ingest_report.ingested_assets}/
              {payload.ingest_report.total_ifc_elements} ingested ·{" "}
              {payload.ingest_report.skipped_elements.length} skipped ·{" "}
              {payload.ingest_report.validation_errors.length} schema issue(s)
            </div>
          )}

        {payload.lidar_report && (
          <div
            data-testid="lidar-diagnostic-banner"
            className="mono"
            style={{
              marginTop: 8,
              padding: "8px 10px",
              fontSize: 10,
              lineHeight: 1.5,
              background: isDiagnosticUnverifiedScan
                ? "rgba(239, 68, 68, 0.12)"
                : "rgba(56, 189, 248, 0.10)",
              border: isDiagnosticUnverifiedScan
                ? "1px solid rgba(239, 68, 68, 0.40)"
                : "1px solid rgba(56, 189, 248, 0.35)",
              borderRadius: 6,
              color: isDiagnosticUnverifiedScan ? "#FCA5A5" : "#BAE6FD",
            }}
          >
            <div style={{ fontWeight: 700, marginBottom: 2 }}>
              {isDiagnosticUnverifiedScan
                ? `DIAGNOSTIC PREVIEW (UNVERIFIED POSE · ${payload.lidar_report.registration_status.toUpperCase()})`
                : `LIDAR DIAGNOSTICS (${payload.lidar_report.registration_status.toUpperCase()})`}
            </div>
            <div>
              Points: {payload.lidar_report.cleaned_point_count}/{payload.lidar_report.raw_point_count} · Scale:{" "}
              {payload.lidar_report.unit_scale_to_m} · RMSE:{" "}
              {payload.lidar_report.registration_rmse_mm !== null
                ? `${payload.lidar_report.registration_rmse_mm.toFixed(2)} mm`
                : "unknown"}
            </div>
            <div>
              Planes: {payload.lidar_report.planes_extracted} · Fitted: {payload.lidar_report.cylinders_fitted} ·
              Matched: {payload.lidar_report.matched_pipes} · Ambig: {payload.lidar_report.ambiguous_cylinders} ·
              Unmatched design: {payload.lidar_report.unmatched_design_pipes.length}
            </div>
            {isDiagnosticUnverifiedScan && (
              <div style={{ marginTop: 3, color: "#FCD34D" }}>
                Approvals disabled until independent structural registration support is verified.
              </div>
            )}
          </div>
        )}

        <div style={{ display: "flex", gap: 6, marginTop: 10, flexWrap: "wrap" }}>
          {[
            ["all", "All"],
            ["mode_a", "Mode A · Clash"],
            ["mode_b", "Mode B · BOQ"],
            ["mode_c", "Mode C · LiDAR"],
          ].map(([key, label]) => (
            <button
              key={key}
              className={`chip ${modeFilter === key ? "active" : ""}`}
              onClick={() => setModeFilter(key)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="findings-list">
        {visibleFindings.length === 0 && (
          <div style={{ fontSize: 12, color: "#8A94A6", padding: 8 }}>
            No findings in this filter. Assets without applicable rules remain marked{" "}
            <strong style={{ color: "#CBD5E1" }}>Unchecked</strong>.
          </div>
        )}
        {visibleFindings.map(({ f, originalIndex }) => {
          const isDuplicateId = duplicateFindingIds.has(f.finding_id);
          const isSelected =
            selectedFindingRef !== null &&
            selectedFindingRef.findingId === f.finding_id &&
            (!isDuplicateId || selectedFindingRef.index === originalIndex);
          const decision = !isDuplicateId ? decisionsByFinding.get(f.finding_id) : undefined;
          const decisionsBlocked =
            hasPendingToleranceDraft || isDuplicateId || isDiagnosticUnverifiedScan;
          return (
            <div
              key={`${f.finding_id}::${originalIndex}`}
              className={`finding-card ${isSelected ? "selected" : ""}`}
              onClick={() => onSelectFinding(f, originalIndex)}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="mono" style={{ fontSize: 11, fontWeight: 600, color: "#38BDF8" }}>
                  {f.rule_id}
                </span>
                <span className={`badge badge-${f.disposition}`}>{f.disposition}</span>
              </div>
              <div className="mono" style={{ fontSize: 11, color: "#94A3B8", marginTop: 4 }}>
                Asset: {f.asset_id}
                {f.related_asset_ids.length > 0 ? ` (+${f.related_asset_ids.join(", ")})` : ""} ·{" "}
                {f.mode.toUpperCase()}
              </div>
              <div style={{ fontSize: 12, lineHeight: 1.45, marginTop: 6, color: "#E2E8F0" }}>
                {f.summary}
              </div>

              {f.mode === "mode_c" &&
                f.observed_value !== null &&
                f.expected_value !== null &&
                f.uncertainty_mm !== null && (
                  <UncertaintyBar
                    observed={f.observed_value}
                    uncertainty={f.uncertainty_mm}
                    limit={f.expected_value}
                    disposition={f.disposition}
                  />
                )}

              {f.cost_impact && (
                <div
                  className="mono"
                  style={{
                    marginTop: 6,
                    padding: "4px 7px",
                    fontSize: 11,
                    background: "rgba(239, 68, 68, 0.1)",
                    borderRadius: 4,
                    color: "#FCA5A5",
                  }}
                >
                  Cost Impact: {f.cost_impact.currency} {f.cost_impact.amount} ({f.cost_impact.rate_source})
                </div>
              )}

              {f.evidence_ids.length > 0 && (
                <div className="mono" style={{ fontSize: 10, color: "#64748B", marginTop: 6 }}>
                  Evidence: {f.evidence_ids.join(", ")}
                </div>
              )}

              {decision ? (
                <div className="mono" style={{ fontSize: 10, color: "#10B981", marginTop: 8 }}>
                  Reviewer decision: {decision.decision.toUpperCase()} by {decision.reviewer_id} (
                  {decision.design_revision ?? report.design_revision})
                </div>
              ) : (
                <div className="decision-row" onClick={(e) => e.stopPropagation()}>
                  <button
                    className="decision-btn"
                    disabled={decisionsBlocked}
                    onClick={() => onRecordDecision(f.finding_id, "accepted")}
                  >
                    Accept
                  </button>
                  <button
                    className="decision-btn"
                    disabled={decisionsBlocked}
                    onClick={() => onRecordDecision(f.finding_id, "overridden")}
                  >
                    Override
                  </button>
                  <button
                    className="decision-btn"
                    disabled={decisionsBlocked}
                    onClick={() => onRecordDecision(f.finding_id, "dismissed")}
                  >
                    Dismiss
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
