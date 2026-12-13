import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Download, RefreshCw, Upload, X } from "lucide-react";
import {
  fetchAuditRun,
  fetchDemoMechanicalRoom,
  getRunExcelUrl,
  rerunAuditRun,
  submitRunDecision,
  uploadIfcAndScanPackage,
  uploadIfcAuditPackage,
} from "./api/client";
import { AuditPanel } from "./components/AuditPanel";
import { SpatialViewport } from "./components/SpatialViewport";
import {
  getApprovalBlockReason,
  type AuditFinding,
  type AuditRunPayload,
  type ColorMode,
} from "./types/spatial";

const ACTIVE_RUN_STORAGE_KEY = "datumgrid_active_run_id";

function readPersistedRunId(): string | null {
  try {
    const qs = new URLSearchParams(window.location.search).get("run_id");
    if (qs && qs.trim()) return qs.trim();
    const stored = window.sessionStorage.getItem(ACTIVE_RUN_STORAGE_KEY);
    return stored && stored.trim() ? stored.trim() : null;
  } catch {
    return null;
  }
}

function writePersistedRunId(runId: string | null): void {
  try {
    if (runId && runId.trim()) {
      window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, runId.trim());
      const url = new URL(window.location.href);
      url.searchParams.set("run_id", runId.trim());
      window.history.replaceState(null, "", url.toString());
    } else {
      window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
      const url = new URL(window.location.href);
      url.searchParams.delete("run_id");
      window.history.replaceState(null, "", url.toString());
    }
  } catch {
    // Ignore storage/history restrictions in constrained environments
  }
}

export function App() {
  const [payload, setPayload] = useState<AuditRunPayload | null>(null);
  const [allowedOffsetMm, setAllowedOffsetMm] = useState<number>(15);
  const [colorMode, setColorMode] = useState<ColorMode>("verdict");
  const [showPointCloud, setShowPointCloud] = useState<boolean>(true);
  const [showObserved, setShowObserved] = useState<boolean>(true);
  const [showClearance, setShowClearance] = useState<boolean>(true);
  const [sectionCutZ, setSectionCutZ] = useState<number>(10.0);
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [selectedFindingRef, setSelectedFindingRef] = useState<{
    findingId: string;
    index: number;
  } | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Full Phase 1.1 + Phase 2B upload package modal state (IFC + optional Raw LiDAR Scan / BOQ / Rates)
  const [showUploadModal, setShowUploadModal] = useState<boolean>(false);
  const [uploadIfcFile, setUploadIfcFile] = useState<File | null>(null);
  const [uploadScanFile, setUploadScanFile] = useState<File | null>(null);
  const [uploadScanUnitScale, setUploadScanUnitScale] = useState<string>("1.0");
  const [uploadAssumeRegistered, setUploadAssumeRegistered] = useState<boolean>(false);
  const [uploadScanResidualMm, setUploadScanResidualMm] = useState<string>("");
  const [uploadProjectId, setUploadProjectId] = useState<string>("");
  const [uploadRevision, setUploadRevision] = useState<string>("IFC-REV-1");
  const [uploadBoqJson, setUploadBoqJson] = useState<string>("");
  const [uploadRatesJson, setUploadRatesJson] = useState<string>("");
  const [uploadObsJson, setUploadObsJson] = useState<string>("");

  // Monotonic sequence guard to reject stale async responses when switching projects
  const reqSeqRef = useRef<number>(0);

  const resetUploadModal = useCallback(() => {
    setUploadIfcFile(null);
    setUploadScanFile(null);
    setUploadScanUnitScale("1.0");
    setUploadAssumeRegistered(false);
    setUploadScanResidualMm("");
    setUploadProjectId("");
    setUploadRevision("IFC-REV-1");
    setUploadBoqJson("");
    setUploadRatesJson("");
    setUploadObsJson("");
  }, []);

  const openUploadModal = useCallback(() => {
    resetUploadModal();
    setShowUploadModal(true);
  }, [resetUploadModal]);

  const closeUploadModal = useCallback(() => {
    setShowUploadModal(false);
    resetUploadModal();
  }, [resetUploadModal]);

  // Always resolve the selected finding dynamically from the ACTIVE audit report (never stale!).
  // If duplicate finding_ids ever appear in a payload, disambiguate by index so clicking a failure
  // can never resolve to an earlier passing finding with the same ID.
  const selectedFinding = useMemo<AuditFinding | null>(() => {
    if (!payload || !selectedFindingRef) return null;
    const matches = payload.audit_report.findings
      .map((f, idx) => ({ f, idx }))
      .filter((x) => x.f.finding_id === selectedFindingRef.findingId);
    if (matches.length === 1) return matches[0].f;
    const exact = matches.find((x) => x.idx === selectedFindingRef.index);
    return exact ? exact.f : null;
  }, [payload, selectedFindingRef]);

  const applyPayload = useCallback((data: AuditRunPayload, resetSelection: boolean) => {
    setPayload(data);
    setAllowedOffsetMm(data.allowed_offset_mm);
    const maxZ = Math.ceil((data.scene.bounds.max[2] ?? 5) + 1.5);
    setSectionCutZ(maxZ);
    if (resetSelection) {
      setSelectedFindingRef(null);
      setSelectedAssetId(null);
    }
  }, []);

  const loadDemo = useCallback(
    async (tol: number, clearPersisted = false) => {
      if (clearPersisted) writePersistedRunId(null);
      const seq = ++reqSeqRef.current;
      setLoading(true);
      setError(null);
      try {
        const data = await fetchDemoMechanicalRoom(tol, true);
        if (seq !== reqSeqRef.current) return;
        applyPayload(data, true);
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        setError(
          err instanceof Error
            ? `${err.message} — start API with: uvicorn spatial_api.app:app --reload --port 8000`
            : "Failed to reach API"
        );
      } finally {
        if (seq === reqSeqRef.current) setLoading(false);
      }
    },
    [applyPayload]
  );

  // Restore previously active run on mount if present; otherwise load the demo once.
  useEffect(() => {
    const savedRunId = readPersistedRunId();
    if (!savedRunId) {
      void loadDemo(15);
      return;
    }
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    void fetchAuditRun(savedRunId)
      .then((data) => {
        if (seq !== reqSeqRef.current) return;
        applyPayload(data, true);
      })
      .catch((err) => {
        if (seq !== reqSeqRef.current) return;
        setError(err instanceof Error ? err.message : `Failed to restore audit run ${savedRunId}`);
      })
      .finally(() => {
        if (seq === reqSeqRef.current) setLoading(false);
      });
  }, [applyPayload, loadDemo]);

  const handleToleranceChange = async (newTol: number) => {
    setAllowedOffsetMm(newTol);
    if (!payload?.run_id) return;
    const committedTol = payload.allowed_offset_mm;
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const updated = await rerunAuditRun(payload.run_id, newTol);
      if (seq !== reqSeqRef.current) return;
      setPayload(updated);
      setAllowedOffsetMm(updated.allowed_offset_mm);
      if (updated.run_id) writePersistedRunId(updated.run_id);
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      // Restore committed run tolerance so slider and active run / Excel export never disagree!
      setAllowedOffsetMm(committedTol);
      setError(err instanceof Error ? err.message : "Failed to rerun audit");
    } finally {
      if (seq === reqSeqRef.current) setLoading(false);
    }
  };

  const handleUploadSubmit = async () => {
    if (!uploadIfcFile) {
      setError("Select an .ifc file first.");
      return;
    }
    let parsedScale = 1.0;
    if (uploadScanFile) {
      const trimmedScale = uploadScanUnitScale.trim();
      parsedScale = Number(trimmedScale);
      if (!trimmedScale || !Number.isFinite(parsedScale) || parsedScale <= 0) {
        setError(
          "Scan unit scale to metres must be a finite positive number (e.g., 1.0 for m or 0.001 for mm)."
        );
        return;
      }
    }
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const data = uploadScanFile
        ? await uploadIfcAndScanPackage({
            ifcFile: uploadIfcFile,
            scanFile: uploadScanFile,
            projectId: uploadProjectId,
            designRevision: uploadRevision,
            submittedBoqJson: uploadBoqJson,
            ratesJson: uploadRatesJson,
            allowedOffsetMm,
            unitScaleToM: parsedScale,
            assumeRegistered: uploadAssumeRegistered,
            registrationResidualMm: uploadScanResidualMm,
          })
        : await uploadIfcAuditPackage({
            ifcFile: uploadIfcFile,
            projectId: uploadProjectId,
            designRevision: uploadRevision,
            submittedBoqJson: uploadBoqJson,
            ratesJson: uploadRatesJson,
            observationsJson: uploadObsJson,
            allowedOffsetMm,
          });
      if (seq !== reqSeqRef.current) return;
      applyPayload(data, true);
      if (data.run_id) writePersistedRunId(data.run_id);
      closeUploadModal();
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setError(err instanceof Error ? err.message : "IFC upload failed");
    } finally {
      if (seq === reqSeqRef.current) setLoading(false);
    }
  };

  const handleSelectFinding = (finding: AuditFinding, index: number) => {
    setSelectedFindingRef({ findingId: finding.finding_id, index });
    setSelectedAssetId(finding.asset_id);
  };

  const approvalBlockReason = getApprovalBlockReason(payload);

  const handleRecordDecision = async (
    findingId: string,
    decision: "accepted" | "overridden" | "dismissed"
  ) => {
    // Block approvals while a tolerance rerun or upload is still pending, or when server/metrology
    // eligibility blocks sign-off (e.g., unverified pose or residual > 10 mm).
    if (!payload?.run_id || loading || approvalBlockReason !== null) return;
    // Block approvals on ambiguous duplicate finding IDs
    const matchCount = payload.audit_report.findings.filter((f) => f.finding_id === findingId).length;
    if (matchCount !== 1) return;
    try {
      const saved = await submitRunDecision(
        payload.run_id,
        findingId,
        decision,
        `Recorded via Spatial Evidence Viewer (${decision})`
      );
      setPayload((prev) =>
        prev && prev.run_id === payload.run_id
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

  const selectedAssetIds = useMemo(() => {
    const s = new Set<string>();
    if (selectedAssetId) s.add(selectedAssetId);
    if (selectedFinding) {
      s.add(selectedFinding.asset_id);
      for (const rid of selectedFinding.related_asset_ids) s.add(rid);
    }
    return s;
  }, [selectedAssetId, selectedFinding]);

  const zMin = payload ? Math.floor(payload.scene.bounds.min[2] - 0.5) : 0;
  const zMax = payload ? Math.ceil(payload.scene.bounds.max[2] + 1.5) : 6;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-dot" />
          <div>
            <div className="brand-title">Spatial Evidence Viewer</div>
            <div className="brand-sub mono">
              {payload
                ? `${payload.project_id} · ${payload.design_revision} · ${payload.run_id} · ${payload.scene.assets.length} assets`
                : "DesignGraph + ObservationGraph + 3-State Metrology"}
            </div>
          </div>
        </div>

        <div className="toolbar">
          <button
            className="btn btn-primary"
            onClick={openUploadModal}
            disabled={loading}
          >
            <Upload size={14} /> Upload Audit Package (.ifc + BOQ)
          </button>
          <button className="btn" onClick={() => void loadDemo(15)} disabled={loading}>
            <RefreshCw size={14} /> {loading ? "Working..." : "Load Demo Room"}
          </button>
          {payload?.run_id ? (
            <a
              className="btn"
              href={getRunExcelUrl(payload.run_id)}
              target="_blank"
              rel="noreferrer"
            >
              <Download size={14} /> Export Run Excel (.xlsx)
            </a>
          ) : (
            <button className="btn" disabled>
              <Download size={14} /> Export Run Excel (.xlsx)
            </button>
          )}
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

      {showUploadModal && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.68)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 50,
            padding: 16,
          }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 560,
              background: "#111620",
              border: "1px solid rgba(255,255,255,0.12)",
              borderRadius: 10,
              padding: 18,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong style={{ fontSize: 14 }}>Upload Project Audit Package</strong>
              <button className="btn" onClick={closeUploadModal}>
                <X size={14} />
              </button>
            </div>
            <label style={{ fontSize: 12 }}>
              IFC4 Design File (required):
              <input
                type="file"
                accept=".ifc"
                onChange={(e) => setUploadIfcFile(e.target.files?.[0] ?? null)}
                style={{ display: "block", marginTop: 4 }}
              />
            </label>
            <label style={{ fontSize: 12 }}>
              Raw LiDAR Point Cloud (.ply, .las, .xyz, .pts — optional diagnostic preview):
              <input
                type="file"
                data-testid="scan-file-input"
                accept=".ply,.las,.xyz,.pts"
                onChange={(e) => setUploadScanFile(e.target.files?.[0] ?? null)}
                style={{ display: "block", marginTop: 4 }}
              />
            </label>
            {uploadScanFile && (
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8, alignItems: "end" }}>
                <label style={{ fontSize: 11 }}>
                  Scan Scale (to m):
                  <input
                    data-testid="scan-unit-scale-input"
                    value={uploadScanUnitScale}
                    onChange={(e) => setUploadScanUnitScale(e.target.value)}
                    placeholder="1.0 (m) or 0.001 (mm)"
                    style={{ width: "100%", marginTop: 4, padding: 5, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
                  />
                </label>
                <label style={{ fontSize: 11 }}>
                  External Residual (mm):
                  <input
                    data-testid="scan-residual-input"
                    value={uploadScanResidualMm}
                    onChange={(e) => setUploadScanResidualMm(e.target.value)}
                    placeholder="optional"
                    style={{ width: "100%", marginTop: 4, padding: 5, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
                  />
                </label>
                <label style={{ fontSize: 11, display: "flex", alignItems: "center", gap: 6, paddingBottom: 6 }}>
                  <input
                    type="checkbox"
                    checked={uploadAssumeRegistered}
                    onChange={(e) => setUploadAssumeRegistered(e.target.checked)}
                  />
                  Pre-registered
                </label>
              </div>
            )}
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <label style={{ fontSize: 12 }}>
                Project ID (optional):
                <input
                  value={uploadProjectId}
                  onChange={(e) => setUploadProjectId(e.target.value)}
                  placeholder="Defaults to IFC Project Name"
                  style={{ width: "100%", marginTop: 4, padding: 6, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
                />
              </label>
              <label style={{ fontSize: 12 }}>
                Design Revision:
                <input
                  value={uploadRevision}
                  onChange={(e) => setUploadRevision(e.target.value)}
                  style={{ width: "100%", marginTop: 4, padding: 6, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
                />
              </label>
            </div>
            <label style={{ fontSize: 12 }}>
              Contractor BOQ JSON (optional):
              <textarea
                rows={3}
                value={uploadBoqJson}
                onChange={(e) => setUploadBoqJson(e.target.value)}
                placeholder='{"submission_id":"BOQ-1","contractor_name":"EPC","lines":[...]}'
                className="mono"
                style={{ width: "100%", marginTop: 4, padding: 6, fontSize: 11, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
              />
            </label>
            <label style={{ fontSize: 12 }}>
              Rate Card JSON (optional):
              <textarea
                rows={2}
                value={uploadRatesJson}
                onChange={(e) => setUploadRatesJson(e.target.value)}
                placeholder='{"pipe_run":{"asset_type":"pipe_run","unit":"m","unit_rate":"185.00","currency":"USD","rate_source":"EPC-2026","effective_date":"2026-12-01"}}'
                className="mono"
                style={{ width: "100%", marginTop: 4, padding: 6, fontSize: 11, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
              />
            </label>
            <label style={{ fontSize: 12 }}>
              Registered Scan Observations JSON (optional):
              <textarea
                rows={2}
                value={uploadObsJson}
                onChange={(e) => setUploadObsJson(e.target.value)}
                placeholder='{"frames":[...],"evidence":[...],"observations":[...]}'
                className="mono"
                style={{ width: "100%", marginTop: 4, padding: 6, fontSize: 11, background: "#0A0D12", color: "#F3F5F8", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 4 }}
              />
            </label>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
              <button className="btn" onClick={closeUploadModal}>
                Cancel
              </button>
              <button className="btn btn-primary" onClick={() => void handleUploadSubmit()} disabled={loading}>
                {loading ? "Auditing..." : "Run Verification Audit"}
              </button>
            </div>
          </div>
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
            selectedAssetIds={selectedAssetIds}
            selectedFinding={selectedFinding}
            onSelectAsset={setSelectedAssetId}
          />

          <div className="hud-bottom-left mono">
            <span>Section Cut Z: {sectionCutZ.toFixed(1)} m</span>
            <input
              type="range"
              min={zMin}
              max={zMax}
              step={0.1}
              value={sectionCutZ}
              onChange={(e) => setSectionCutZ(Number(e.target.value))}
            />
            <span>Orbit: drag · Zoom: scroll · Click 3D asset or finding</span>
          </div>
        </div>

        <AuditPanel
          payload={payload}
          allowedOffsetMm={allowedOffsetMm}
          pendingRerun={loading}
          onChangeTolerance={(val) => void handleToleranceChange(val)}
          selectedFindingRef={selectedFindingRef}
          onSelectFinding={handleSelectFinding}
          onRecordDecision={(fid, dec) => void handleRecordDecision(fid, dec)}
        />
      </main>
    </div>
  );
}

export default App;
