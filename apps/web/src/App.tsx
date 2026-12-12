import { useCallback, useEffect, useRef, useState } from "react";
import { Download, RefreshCw, Upload } from "lucide-react";
import {
  fetchDemoMechanicalRoom,
  getDemoExcelUrl,
  submitReviewerDecision,
  uploadIfcForAudit,
} from "./api/client";
import { AuditPanel } from "./components/AuditPanel";
import { SpatialViewport } from "./components/SpatialViewport";
import type { AuditFinding, ColorMode, DemoAuditPayload } from "./types/spatial";

export function App() {
  const [payload, setPayload] = useState<DemoAuditPayload | null>(null);
  const [allowedOffsetMm, setAllowedOffsetMm] = useState<number>(15);
  const [colorMode, setColorMode] = useState<ColorMode>("verdict");
  const [showPointCloud, setShowPointCloud] = useState<boolean>(true);
  const [showObserved, setShowObserved] = useState<boolean>(true);
  const [showClearance, setShowClearance] = useState<boolean>(true);
  const [sectionCutZ, setSectionCutZ] = useState<number>(5.0);
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [selectedFinding, setSelectedFinding] = useState<AuditFinding | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadDemo = useCallback(async (tol: number) => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchDemoMechanicalRoom(tol, true);
      setPayload(data);
    } catch (err) {
      setError(
        err instanceof Error
          ? `${err.message} — start API with: uvicorn spatial_api.app:app --reload --port 8000`
          : "Failed to reach API"
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDemo(allowedOffsetMm);
  }, [allowedOffsetMm, loadDemo]);

  const handleIfcUpload = async (file: File) => {
    setLoading(true);
    setError(null);
    try {
      const data = await uploadIfcForAudit(file, allowedOffsetMm);
      setPayload(data);
      setSelectedFinding(null);
      setSelectedAssetId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "IFC upload failed");
    } finally {
      setLoading(false);
    }
  };

  const handleSelectFinding = (finding: AuditFinding) => {
    setSelectedFinding(finding);
    setSelectedAssetId(finding.asset_id);
  };

  const handleRecordDecision = async (
    findingId: string,
    decision: "accepted" | "overridden" | "dismissed"
  ) => {
    if (!payload) return;
    try {
      const saved = await submitReviewerDecision(
        payload.project_id,
        findingId,
        decision,
        `Recorded via Spatial Evidence Viewer (${decision})`
      );
      setPayload((prev) =>
        prev
          ? {
              ...prev,
              audit_report: {
                ...prev.audit_report,
                reviewer_decisions: [...prev.audit_report.reviewer_decisions, saved],
              },
            }
          : prev
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save decision");
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-dot" />
          <div>
            <div className="brand-title">Spatial Evidence Viewer</div>
            <div className="brand-sub mono">
              {payload
                ? `${payload.project_id} · ${payload.audit_report.design_revision} · ${payload.scene.assets.length} assets`
                : "DesignGraph + ObservationGraph + 3-State Metrology"}
            </div>
          </div>
        </div>

        <div className="toolbar">
          <input
            ref={fileInputRef}
            type="file"
            accept=".ifc"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleIfcUpload(f);
            }}
          />
          <button
            className="btn btn-primary"
            onClick={() => fileInputRef.current?.click()}
            disabled={loading}
          >
            <Upload size={14} /> Upload IFC4
          </button>
          <button className="btn" onClick={() => void loadDemo(allowedOffsetMm)} disabled={loading}>
            <RefreshCw size={14} /> {loading ? "Loading..." : "Mechanical Room Demo"}
          </button>
          <a
            className="btn"
            href={getDemoExcelUrl(allowedOffsetMm, true)}
            target="_blank"
            rel="noreferrer"
          >
            <Download size={14} /> Export Audit + BOM (.xlsx)
          </a>
        </div>
      </header>

      {error && (
        <div
          className="mono"
          style={{
            padding: "8px 16px",
            background: "rgba(239, 68, 68, 0.14)",
            borderBottom: "1px solid rgba(239, 68, 68, 0.35)",
            color: "#FCA5A5",
            fontSize: 12,
          }}
        >
          {error}
        </div>
      )}

      <main className="workspace">
        <div className="viewport-wrap">
          <div className="hud-top-left">
            {(["verdict", "type", "provenance"] as ColorMode[]).map((m) => (
              <button
                key={m}
                className={`chip ${colorMode === m ? "active" : ""}`}
                onClick={() => setColorMode(m)}
              >
                Color: {m}
              </button>
            ))}
            <button
              className={`chip ${showPointCloud ? "active" : ""}`}
              onClick={() => setShowPointCloud((v) => !v)}
            >
              LiDAR Cloud
            </button>
            <button
              className={`chip ${showObserved ? "active" : ""}`}
              onClick={() => setShowObserved((v) => !v)}
            >
              As-Built Overlay
            </button>
            <button
              className={`chip ${showClearance ? "active" : ""}`}
              onClick={() => setShowClearance((v) => !v)}
            >
              Clearance Zones
            </button>
          </div>

          <SpatialViewport
            sceneData={payload?.scene ?? null}
            colorMode={colorMode}
            showPointCloud={showPointCloud}
            showObserved={showObserved}
            showClearance={showClearance}
            sectionCutZ={sectionCutZ}
            selectedAssetId={selectedAssetId}
            selectedFinding={selectedFinding}
            onSelectAsset={setSelectedAssetId}
          />

          <div className="hud-bottom-left mono">
            <span>Section Cut Z: {sectionCutZ.toFixed(1)} m</span>
            <input
              type="range"
              min={0.5}
              max={6.0}
              step={0.1}
              value={sectionCutZ}
              onChange={(e) => setSectionCutZ(Number(e.target.value))}
            />
            <span>Orbit: drag · Zoom: scroll · Inspect: click 3D asset or finding</span>
          </div>
        </div>

        <AuditPanel
          report={payload?.audit_report ?? null}
          allowedOffsetMm={allowedOffsetMm}
          onChangeTolerance={setAllowedOffsetMm}
          selectedFindingId={selectedFinding?.finding_id ?? null}
          onSelectFinding={handleSelectFinding}
          onRecordDecision={handleRecordDecision}
        />
      </main>
    </div>
  );
}

export default App;
