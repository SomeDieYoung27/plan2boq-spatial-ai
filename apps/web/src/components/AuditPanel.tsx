import { useState } from "react";
import type { AuditFinding, AuditReport, ReviewerDecision } from "../types/spatial";

interface Props {
  report: AuditReport | null;
  allowedOffsetMm: number;
  onChangeTolerance: (val: number) => void;
  selectedFindingId: string | null;
  onSelectFinding: (finding: AuditFinding) => void;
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
  report,
  allowedOffsetMm,
  onChangeTolerance,
  selectedFindingId,
  onSelectFinding,
  onRecordDecision,
}: Props) {
  const [modeFilter, setModeFilter] = useState<string>("all");

  if (!report) {
    return (
      <aside className="sidebar">
        <div className="sidebar-section" style={{ color: "#8A94A6", fontSize: 13 }}>
          Load the Mechanical Room Demo or upload an IFC4 file to inspect deterministic verification findings.
        </div>
      </aside>
    );
  }

  const counts = {
    fail: report.findings.filter((f) => f.disposition === "fail").length,
    review: report.findings.filter((f) => f.disposition === "review").length,
    pass: report.findings.filter((f) => f.disposition === "pass").length,
  };

  const decisionsByFinding = new Map<string, ReviewerDecision>();
  for (const d of report.reviewer_decisions) {
    decisionsByFinding.set(d.finding_id, d);
  }

  const visibleFindings = report.findings.filter(
    (f) => modeFilter === "all" || f.mode === modeFilter
  );

  return (
    <aside className="sidebar">
      <div className="sidebar-section">
        <div className="summary-grid">
          <div className="stat-card">
            <div className="stat-label">Fail</div>
            <div className="stat-val mono" style={{ color: "#EF4444" }}>
              {counts.fail}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Review</div>
            <div className="stat-val mono" style={{ color: "#F59E0B" }}>
              {counts.review}
            </div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Pass</div>
            <div className="stat-val mono" style={{ color: "#10B981" }}>
              {counts.pass}
            </div>
          </div>
        </div>

        <div style={{ marginTop: 12 }}>
          <div
            className="mono"
            style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "#8A94A6" }}
          >
            <span>Allowed Pipe Lateral Tolerance</span>
            <strong style={{ color: "#F3F5F8" }}>{allowedOffsetMm} mm</strong>
          </div>
          <input
            type="range"
            min={5}
            max={30}
            step={1}
            value={allowedOffsetMm}
            onChange={(e) => onChangeTolerance(Number(e.target.value))}
            style={{ width: "100%", marginTop: 4 }}
          />
        </div>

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
        {visibleFindings.map((f) => {
          const isSelected = f.finding_id === selectedFindingId;
          const decision = decisionsByFinding.get(f.finding_id);
          return (
            <div
              key={f.finding_id}
              className={`finding-card ${isSelected ? "selected" : ""}`}
              onClick={() => onSelectFinding(f)}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="mono" style={{ fontSize: 11, fontWeight: 600, color: "#38BDF8" }}>
                  {f.rule_id}
                </span>
                <span className={`badge badge-${f.disposition}`}>{f.disposition}</span>
              </div>
              <div className="mono" style={{ fontSize: 11, color: "#94A3B8", marginTop: 4 }}>
                Asset: {f.asset_id} · {f.mode.toUpperCase()}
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
                  Reviewer decision: {decision.decision.toUpperCase()} by {decision.reviewer_id}
                </div>
              ) : (
                <div className="decision-row" onClick={(e) => e.stopPropagation()}>
                  <button
                    className="decision-btn"
                    onClick={() => onRecordDecision(f.finding_id, "accepted")}
                  >
                    Accept
                  </button>
                  <button
                    className="decision-btn"
                    onClick={() => onRecordDecision(f.finding_id, "overridden")}
                  >
                    Override
                  </button>
                  <button
                    className="decision-btn"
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
