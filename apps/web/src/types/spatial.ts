export type Disposition = "pass" | "review" | "fail";
export type AssetVerdict = Disposition | "unchecked";
export type ColorMode = "verdict" | "type" | "provenance";

export interface CylinderGeom {
  kind: "cylinder3d";
  start: [number, number, number];
  end: [number, number, number];
  radius_m: number;
  length_m: number;
  diameter_mm: number;
}

export interface BoxGeom {
  kind: "box3d";
  center: [number, number, number];
  size: [number, number, number];
  yaw_rad: number;
}

export interface PointGeom {
  kind: "point3d";
  point: [number, number, number];
}

export type WorldGeom = CylinderGeom | BoxGeom | PointGeom;

export interface AssetClaimView {
  claim_id: string;
  property_name: string;
  value: number | string;
  unit: string;
  origin: string;
  evidence_id: string;
  source_id: string;
  source_revision: string;
  active: boolean;
}

export interface SceneAsset {
  asset_id: string;
  asset_type: string;
  tag: string;
  level_id: string;
  geometry: WorldGeom;
  geometry_quality: string;
  verdict: AssetVerdict;
  provenance: string;
  finding_ids: string[];
  evidence_ids: string[];
  claims: AssetClaimView[];
  metadata: Record<string, string>;
}

export interface SceneObservation {
  observation_id: string;
  capture_id: string;
  matched_asset_id: string | null;
  sensor_tier: string;
  uncertainty_mm: number | null;
  registration_residual_mm: number | null;
  geometry: WorldGeom;
}

export interface SceneData {
  project_id: string;
  design_revision: string;
  assets: SceneAsset[];
  observations: SceneObservation[];
  point_cloud: number[];
  bounds: {
    min: [number, number, number];
    max: [number, number, number];
    center: [number, number, number];
    radius: number;
  };
}

export interface CostImpact {
  amount: string;
  currency: string;
  rate_source: string;
  effective_date: string;
  basis: string;
}

export interface AuditFinding {
  finding_id: string;
  rule_id: string;
  rule_version: string;
  mode: "mode_a" | "mode_b" | "mode_c" | "mode_d";
  asset_id: string;
  related_asset_ids: string[];
  design_revision: string;
  evidence_ids: string[];
  expected_value: number | null;
  observed_value: number | null;
  unit: string;
  uncertainty_mm: number | null;
  location: { x: number; y: number; z: number } | null;
  disposition: Disposition;
  summary: string;
  cost_impact: CostImpact | null;
}

export interface ReviewerDecision {
  finding_id: string;
  reviewer_id: string;
  decision: "accepted" | "overridden" | "dismissed";
  note: string;
  design_revision?: string | null;
  run_id?: string | null;
  timestamp: string;
}

export interface AuditReport {
  project_id: string;
  design_revision: string;
  engine_version: string;
  findings: AuditFinding[];
  reviewer_decisions: ReviewerDecision[];
}

export interface IngestReport {
  source_file: string;
  ifc_schema: string;
  unit_scale_to_m: number;
  total_ifc_elements: number;
  ingested_assets: number;
  skipped_elements: string[];
  validation_errors: string[];
}

export interface LidarReport {
  capture_id: string;
  scan_frame_id: string;
  evidence_id: string;
  raw_point_count: number;
  cleaned_point_count: number;
  unit_scale_to_m: number;
  storey_elevations_m: number[];
  registration_status:
    | "verified"
    | "assumed_external"
    | "underdetermined"
    | "globally_ambiguous"
    | "no_independent_reference"
    | "failed";
  registration_pose_observable: boolean;
  registration_min_eig_ratio: number;
  registration_rmse_mm: number | null;
  registration_p95_mm: number | null;
  registration_fitness: number;
  registration_converged: boolean;
  planes_extracted: number;
  cylinders_fitted: number;
  matched_pipes: number;
  ambiguous_cylinders: number;
  unmatched_cylinders: number;
  unmatched_design_pipes: string[];
}

export interface AuditRunPayload {
  run_id: string;
  project_id: string;
  design_revision: string;
  allowed_offset_mm: number;
  ingest_report: IngestReport | null;
  lidar_report?: LidarReport | null;
  approval_eligible?: boolean;
  approval_block_reason?: string | null;
  audit_report: AuditReport;
  scene: SceneData;
  has_observations: boolean;
  has_boq_lines: boolean;
  has_rates: boolean;
}

export function getApprovalBlockReason(payload: AuditRunPayload | null): string | null {
  if (!payload) return null;
  if (payload.approval_eligible === false) {
    return payload.approval_block_reason ?? "Reviewer sign-off is disabled for this audit run.";
  }
  const lr = payload.lidar_report;
  if (lr) {
    if (lr.registration_status !== "verified" && lr.registration_status !== "assumed_external") {
      return `Approvals disabled until independent structural registration support is verified (${lr.registration_status.toUpperCase()}).`;
    }
    if (lr.registration_rmse_mm === null || lr.registration_rmse_mm > 10.0) {
      return `Approvals disabled: registration residual (${lr.registration_rmse_mm ?? "unknown"} mm) exceeds the 10.0 mm quality limit.`;
    }
  }
  return null;
}
