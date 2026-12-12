export type Disposition = "pass" | "review" | "fail";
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
  verdict: Disposition;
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
  timestamp: string;
}

export interface AuditReport {
  project_id: string;
  design_revision: string;
  engine_version: string;
  findings: AuditFinding[];
  reviewer_decisions: ReviewerDecision[];
}

export interface DemoAuditPayload {
  project_id: string;
  allowed_offset_mm?: number;
  ingest_report?: {
    source_file: string;
    ifc_schema: string;
    ingested_assets: number;
    validation_errors: string[];
  };
  audit_report: AuditReport;
  scene: SceneData;
}
