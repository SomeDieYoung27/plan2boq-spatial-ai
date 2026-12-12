import type { DemoAuditPayload, ReviewerDecision } from "../types/spatial";

const API_BASE =
  (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE_URL ??
  "http://localhost:8000";

export async function fetchDemoMechanicalRoom(
  allowedOffsetMm: number,
  includeClearanceClash: boolean
): Promise<DemoAuditPayload> {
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

export async function uploadIfcForAudit(
  file: File,
  allowedOffsetMm: number
): Promise<DemoAuditPayload> {
  const form = new FormData();
  form.append("ifc_file", file);
  form.append("allowed_offset_mm", String(allowedOffsetMm));
  const res = await fetch(`${API_BASE}/api/v1/audit/ifc`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw new Error(`IFC upload failed (${res.status}): ${await res.text()}`);
  }
  return res.json();
}

export async function submitReviewerDecision(
  projectId: string,
  findingId: string,
  decision: "accepted" | "overridden" | "dismissed",
  note: string
): Promise<ReviewerDecision> {
  const res = await fetch(`${API_BASE}/api/v1/projects/${encodeURIComponent(projectId)}/decisions`, {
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
    throw new Error(`Decision save failed (${res.status})`);
  }
  return res.json();
}

export function getDemoExcelUrl(allowedOffsetMm: number, includeClearanceClash: boolean): string {
  const qs = new URLSearchParams({
    seed: "42",
    allowed_offset_mm: String(allowedOffsetMm),
    include_clearance_clash: String(includeClearanceClash),
  });
  return `${API_BASE}/api/v1/demo/mechanical-room/excel?${qs.toString()}`;
}
