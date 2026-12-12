import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { AuditRunPayload } from "../types/spatial";

// Mock WebGL Three.js viewport so DOM workflow tests run cleanly in jsdom / headless CI
vi.mock("../components/SpatialViewport", () => ({
  SpatialViewport: () => <div data-testid="mock-viewport" />,
}));

function makePayload(overrides: Partial<AuditRunPayload>): AuditRunPayload {
  return {
    run_id: "run-demo-001",
    project_id: "DC-MECH-001",
    design_revision: "REV-A",
    allowed_offset_mm: 15,
    has_observations: true,
    has_boq_lines: true,
    has_rates: true,
    ingest_report: null,
    audit_report: {
      project_id: overrides.project_id ?? "DC-MECH-001",
      design_revision: overrides.design_revision ?? "REV-A",
      engine_version: "0.1.2",
      findings: [
        {
          finding_id: "find-modec-1",
          rule_id: "MODE_C_TOLERANCE",
          rule_version: "1.0.0",
          mode: "mode_c",
          asset_id: "asset-pipe-1",
          related_asset_ids: [],
          design_revision: overrides.design_revision ?? "REV-A",
          evidence_ids: ["ev-lidar-1"],
          expected_value: 0,
          observed_value: 24,
          unit: "mm",
          uncertainty_mm: 3,
          location: { x: 2, y: 2, z: 3 },
          disposition: "fail",
          summary: "Pipe offset 24 mm +/- 3 mm exceeds 15 mm tolerance.",
          cost_impact: null,
        },
      ],
      reviewer_decisions: [],
    },
    scene: {
      project_id: overrides.project_id ?? "DC-MECH-001",
      design_revision: overrides.design_revision ?? "REV-A",
      bounds: { min: [0, 0, 0], max: [10, 6, 4], center: [5, 3, 2], radius: 7 },
      assets: [
        {
          asset_id: "asset-pipe-1",
          asset_type: "pipe_run",
          tag: "CHW-HDR-A",
          level_id: "L1",
          verdict: "fail",
          provenance: "measured",
          geometry_quality: "exact_parametric",
          finding_ids: ["find-modec-1"],
          evidence_ids: ["ev-1"],
          claims: [],
          geometry: {
            kind: "cylinder3d",
            start: [1, 2, 3],
            end: [9, 2, 3],
            radius_m: 0.1,
            length_m: 8,
            diameter_mm: 200,
          },
          metadata: {},
        },
      ],
      observations: [],
      point_cloud: [],
    },
    ...overrides,
  };
}

describe("Phase 1.1 Spatial Evidence Viewer workflow regression", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("retains uploaded IFC project identity across header, tolerance rerun, decision save, and Excel export", async () => {
    const demoPayload = makePayload({
      run_id: "run-demo-001",
      project_id: "DC-MECH-001",
      design_revision: "REV-A",
    });
    const uploadedPayload = makePayload({
      run_id: "run-ind-444",
      project_id: "IND-DC-PLANT-MM",
      design_revision: "IFC-REV-7",
      has_observations: true,
    });
    const rerunPayload = makePayload({
      run_id: "run-ind-445",
      project_id: "IND-DC-PLANT-MM",
      design_revision: "IFC-REV-7",
      allowed_offset_mm: 25,
      has_observations: true,
    });

    const calledUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calledUrls.push(`${init?.method ?? "GET"} ${url}`);

      if (url.includes("/api/v1/demo/mechanical-room")) {
        return new Response(JSON.stringify(demoPayload), { status: 200 });
      }
      if (url.includes("/api/v1/audit/ifc")) {
        return new Response(JSON.stringify(uploadedPayload), { status: 200 });
      }
      if (url.includes("/api/v1/runs/run-ind-444/rerun")) {
        return new Response(JSON.stringify(rerunPayload), { status: 200 });
      }
      if (url.includes("/api/v1/runs/run-ind-445/decisions")) {
        return new Response(
          JSON.stringify({
            finding_id: "find-modec-1",
            reviewer_id: "reviewer-web-01",
            decision: "accepted",
            note: "Recorded via Spatial Evidence Viewer (accepted)",
            design_revision: "IFC-REV-7",
            run_id: "run-ind-445",
            decided_at: "2026-12-12T12:00:00Z",
          }),
          { status: 200 }
        );
      }
      return new Response("Not found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    // 1. Initial demo mounts cleanly
    await waitFor(() => {
      expect(screen.getByText(/DC-MECH-001/)).toBeTruthy();
    });

    // 2. Open Upload modal & upload independent IFC project
    fireEvent.click(screen.getByRole("button", { name: /Upload Audit Package/i }));
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const ifcFile = new File(["ISO-10303-21;"], "ind_dc_plant.ifc", { type: "application/octet-stream" });
    fireEvent.change(fileInput, { target: { files: [ifcFile] } });
    fireEvent.click(screen.getByRole("button", { name: /Run Verification Audit/i }));

    // 3. Header MUST display uploaded project_id & run_id (NEVER "undefined"!)
    await waitFor(() => {
      expect(screen.getByText(/IND-DC-PLANT-MM · IFC-REV-7 · run-ind-444/)).toBeTruthy();
    });
    expect(document.body.textContent).not.toContain("undefined");

    // 4. Export Excel link MUST point to /api/v1/runs/run-ind-444/excel (NEVER demo!)
    const excelLink = screen.getByRole("link", { name: /Export Run Excel/i }) as HTMLAnchorElement;
    expect(excelLink.href).toContain("/api/v1/runs/run-ind-444/excel");
    expect(excelLink.href).not.toContain("/demo/");

    // 5. Changing tolerance slider MUST call /api/v1/runs/run-ind-444/rerun (NEVER /demo/)
    const ranges = document.querySelectorAll('input[type="range"]');
    const tolSlider = ranges[ranges.length - 1] as HTMLInputElement;
    fireEvent.change(tolSlider, { target: { value: "25" } });

    await waitFor(() => {
      expect(screen.getByText(/IND-DC-PLANT-MM · IFC-REV-7 · run-ind-445/)).toBeTruthy();
    });
    expect(calledUrls.some((u) => u.includes("POST") && u.includes("/api/v1/runs/run-ind-444/rerun"))).toBe(true);
    // Demo endpoint was only called once (on initial mount), never on tolerance change!
    expect(calledUrls.filter((u) => u.includes("/api/v1/demo/")).length).toBe(1);

    // 6. Export Excel link updates to the new rerun ID
    const updatedExcel = screen.getByRole("link", { name: /Export Run Excel/i }) as HTMLAnchorElement;
    expect(updatedExcel.href).toContain("/api/v1/runs/run-ind-445/excel");

    // 7. Clicking Accept on the finding MUST post to /api/v1/runs/run-ind-445/decisions
    fireEvent.click(screen.getByText(/Pipe offset 24 mm/i));
    const acceptBtn = await screen.findByRole("button", { name: /^Accept$/i });
    fireEvent.click(acceptBtn);

    await waitFor(() => {
      expect(
        calledUrls.some((u) => u.includes("POST") && u.includes("/api/v1/runs/run-ind-445/decisions"))
      ).toBe(true);
    });
    expect(calledUrls.some((u) => u.includes("undefined"))).toBe(false);
  });
});
