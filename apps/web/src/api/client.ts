import type { AuditRunPayload, ReviewerDecision } from "../types/spatial";

const API_BASE =
  (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE_URL ??
  "http://localhost:8000";

export async function fetchDemoMechanicalRoom(
  allowedOffsetMm: number,
  includeClearanceClash: boolean
): Promise<AuditRunPayload> {
  const qs = new URLSearchParams({
    seed: "42",
    allowed_offset_mm: String(allowedOffsetMm),
    include_clearance_clash: String(includeClearanceClash),
  });
  const res = await fetch(`${API_BASE}/api/v1/demo/mechanical-room?${qs.toString()}`);
  if (!res.ok) {
    throw new Error(`API error (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export interface UploadAuditPackageOptions {
  ifcFile: File;
  projectId?: string;
  designRevision?: string;
  submittedBoqJson?: string;
  ratesJson?: string;
  observationsJson?: string;
  allowedOffsetMm: number;
}

export interface UploadIfcScanPackageOptions {
  ifcFile: File;
  scanFile: File;
  projectId?: string;
  designRevision?: string;
  submittedBoqJson?: string;
  ratesJson?: string;
  allowedOffsetMm: number;
  unitScaleToM: number;
  assumeRegistered: boolean;
  registrationResidualMm?: string;
}

export async function uploadIfcAndScanPackage(
  opts: UploadIfcScanPackageOptions
): Promise<AuditRunPayload> {
  const form = new FormData();
  form.append("ifc_file", opts.ifcFile);
  form.append("scan_file", opts.scanFile);
  form.append("allowed_offset_mm", String(opts.allowedOffsetMm));
  form.append("unit_scale_to_m", String(opts.unitScaleToM));
  form.append("assume_registered", String(opts.assumeRegistered));
  if (opts.projectId?.trim()) form.append("project_id", opts.projectId.trim());
  if (opts.designRevision?.trim()) form.append("design_revision", opts.designRevision.trim());
  if (opts.submittedBoqJson?.trim()) form.append("submitted_boq_json", opts.submittedBoqJson.trim());
  if (opts.ratesJson?.trim()) form.append("rates_json", opts.ratesJson.trim());
  if (opts.registrationResidualMm?.trim()) {
    form.append("registration_residual_mm", opts.registrationResidualMm.trim());
  }

  const res = await fetch(`${API_BASE}/api/v1/audit/ifc-scan`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw new Error(`IFC + LiDAR scan upload failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export async function uploadIfcAuditPackage(
  opts: UploadAuditPackageOptions
): Promise<AuditRunPayload> {
  const form = new FormData();
  form.append("ifc_file", opts.ifcFile);
  form.append("allowed_offset_mm", String(opts.allowedOffsetMm));
  if (opts.projectId?.trim()) form.append("project_id", opts.projectId.trim());
  if (opts.designRevision?.trim()) form.append("design_revision", opts.designRevision.trim());
  if (opts.submittedBoqJson?.trim()) form.append("submitted_boq_json", opts.submittedBoqJson.trim());
  if (opts.ratesJson?.trim()) form.append("rates_json", opts.ratesJson.trim());
  if (opts.observationsJson?.trim()) form.append("observations_json", opts.observationsJson.trim());

  const res = await fetch(`${API_BASE}/api/v1/audit/ifc`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw new Error(`IFC upload failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export async function fetchAuditRun(runId: string): Promise<AuditRunPayload> {
  const res = await fetch(`${API_BASE}/api/v1/runs/${encodeURIComponent(runId)}`);
  if (!res.ok) {
    throw new Error(`Failed to restore audit run ${runId} (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export async function rerunAuditRun(
  runId: string,
  allowedOffsetMm: number
): Promise<AuditRunPayload> {
  const qs = new URLSearchParams({ allowed_offset_mm: String(allowedOffsetMm) });
  const res = await fetch(`${API_BASE}/api/v1/runs/${encodeURIComponent(runId)}/rerun?${qs.toString()}`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(`Audit rerun failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export async function submitRunDecision(
  runId: string,
  findingId: string,
  decision: "accepted" | "overridden" | "dismissed",
  note: string
): Promise<ReviewerDecision> {
  const res = await fetch(`${API_BASE}/api/v1/runs/${encodeURIComponent(runId)}/decisions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      finding_id: findingId,
      reviewer_id: "reviewer-web-01",
      decision,
      note,
    }),
  });
  if (!res.ok) {
    throw new Error(`Decision save failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export function getRunExcelUrl(runId: string): string {
  return `${API_BASE}/api/v1/runs/${encodeURIComponent(runId)}/excel`;
}
