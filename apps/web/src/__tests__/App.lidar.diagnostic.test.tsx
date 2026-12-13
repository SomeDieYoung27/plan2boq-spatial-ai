import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { AuditRunPayload } from "../types/spatial";

vi.mock("../components/SpatialViewport", () => ({
  SpatialViewport: () => <div data-testid="mock-viewport" />,
}));

function makeScanPayload(registrationStatus: "verified" | "underdetermined"): AuditRunPayload {
  return {
    run_id: `run-lidar-${registrationStatus}`,
    project_id: "DC-SCAN-SITE",
    design_revision: "IFC-REV-2",
    allowed_offset_mm: 15,
    has_observations: true,
    has_boq_lines: false,
    has_rates: false,
    ingest_report: null,
    lidar_report: {
      capture_id: "cap-lidar-01",
      scan_frame_id: "scan_cap-lidar-01",
      evidence_id: "ev-lidar-cap-lidar-01",
      raw_point_count: 2150,
      cleaned_point_count: 1980,
      unit_scale_to_m: 0.001,
      storey_elevations_m: [0.0],
      registration_status: registrationStatus,
      registration_pose_observable: registrationStatus === "verified",
      registration_min_eig_ratio: registrationStatus === "verified" ? 0.22 : 0.0,
      registration_rmse_mm: registrationStatus === "verified" ? 1.15 : null,
      registration_p95_mm: registrationStatus === "verified" ? 2.1 : null,
      registration_fitness: registrationStatus === "verified" ? 0.91 : 0.4,
      registration_converged: registrationStatus === "verified",
      planes_extracted: 3,
      cylinders_fitted: 1,
      matched_pipes: 1,
      ambiguous_cylinders: 0,
      unmatched_cylinders: 0,
      unmatched_design_pipes: ["pipe-unscanned-02"],
    },
    audit_report: {
      project_id: "DC-SCAN-SITE",
      design_revision: "IFC-REV-2",
      engine_version: "0.1.2",
      findings: [
        {
          finding_id: "find-offset-scan-01",
          rule_id: "MODE_C_PIPE_LATERAL_OFFSET",
          rule_version: "1.3.0",
          mode: "mode_c",
          asset_id: "pipe-01",
          related_asset_ids: [],
          design_revision: "IFC-REV-2",
          evidence_ids: ["ev-lidar-cap-lidar-01"],
          expected_value: 15,
          observed_value: 30,
          unit: "mm",
          uncertainty_mm: registrationStatus === "verified" ? 1.8 : null,
          location: { x: 5, y: 2, z: 3 },
          disposition: registrationStatus === "verified" ? "fail" : "review",
          summary:
            registrationStatus === "verified"
              ? "CHW-HDR-A lateral offset 30.0 +/- 1.8 mm exceeds 15 mm."
              : "Missing registration quality metadata on CHW-HDR-A; route to review.",
          cost_impact: null,
        },
      ],
      reviewer_decisions: [],
    },
    scene: {
      project_id: "DC-SCAN-SITE",
      design_revision: "IFC-REV-2",
      bounds: { min: [0, 0, 0], max: [10, 6, 4], center: [5, 3, 2], radius: 7 },
      assets: [],
      observations: [],
      point_cloud: [1, 2, 3],
    },
  };
}

describe("Phase 2B LiDAR .ply/.las diagnostic preview workflow", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("uploads IFC + raw .ply scan to /api/v1/audit/ifc-scan, renders diagnostics, and blocks sign-off on underdetermined pose", async () => {
    const called: Array<{ url: string; body?: BodyInit | null }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      called.push({ url, body: init?.body });
      if (url.includes("/api/v1/demo/mechanical-room")) {
        return new Response(JSON.stringify(makeScanPayload("verified")), { status: 200 });
      }
      if (url.includes("/api/v1/audit/ifc-scan")) {
        return new Response(JSON.stringify(makeScanPayload("underdetermined")), { status: 200 });
      }
      return new Response("Not found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await screen.findByText(/run-lidar-verified/);

    // Open modal and select BOTH .ifc and raw .ply scan file with mm scale (0.001)
    fireEvent.click(screen.getByRole("button", { name: /Upload Audit Package/i }));
    const ifcInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const scanInput = screen.getByTestId("scan-file-input") as HTMLInputElement;
    fireEvent.change(ifcInput, {
      target: { files: [new File(["ISO-10303-21;"], "site.ifc")] },
    });
    fireEvent.change(scanInput, {
      target: { files: [new File(["ply\n"], "site_mm.ply")] },
    });
    const scaleInput = screen.getByTestId("scan-unit-scale-input") as HTMLInputElement;
    fireEvent.change(scaleInput, { target: { value: "0.001" } });

    fireEvent.click(screen.getByRole("button", { name: /Run Verification Audit/i }));

    await waitFor(() => {
      expect(screen.getByText(/run-lidar-underdetermined/)).toBeTruthy();
    });

    // Verify request hit /api/v1/audit/ifc-scan with scan_file and unit_scale_to_m=0.001
    const uploadCall = called.find((c) => c.url.includes("/api/v1/audit/ifc-scan"));
    expect(uploadCall).toBeTruthy();
    const form = uploadCall!.body as FormData;
    expect((form.get("scan_file") as File).name).toBe("site_mm.ply");
    expect(form.get("unit_scale_to_m")).toBe("0.001");

    // Verify Diagnostic Preview banner renders pose status & unmatched design pipe count
    const banner = screen.getByTestId("lidar-diagnostic-banner");
    expect(banner.textContent).toContain("DIAGNOSTIC PREVIEW");
    expect(banner.textContent).toContain("UNDERDETERMINED");
    expect(banner.textContent).toContain("Unmatched design: 1");

    // Verify Accept / Override / Dismiss buttons are DISABLED on unverified diagnostic scans!
    const acceptBtn = screen.getByRole("button", { name: /^Accept$/i }) as HTMLButtonElement;
    expect(acceptBtn.disabled).toBe(true);
    fireEvent.click(acceptBtn);
    expect(called.some((c) => c.url.includes("/decisions"))).toBe(false);
  });
});
