// Copy to apps/web/src/__tests__ in a disposable checkout. Mock HTTP and WebGL.
import {afterEach, expect, it, vi} from "vitest";
import {act, cleanup, fireEvent, render, screen} from "@testing-library/react";
import App from "../App";

vi.mock("../components/SpatialViewport", () => ({SpatialViewport: () => <div/>}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

function reply(id: string, status: string, residual: number | null = null, tol = 15) {
  const supported = status === "verified" || status === "assumed_external";
  const review = !supported || (residual ?? 0) > 10;
  return new Response(JSON.stringify({
    project_id:"review-plant", design_revision:"R2", run_id:id, allowed_offset_mm:tol,
    has_observations:true, has_rates:false, has_boq_lines:false, ingest_report:null,
    lidar_report: id === "demo-id" ? null : {
      capture_id:"c", scan_frame_id:"f", evidence_id:"e", raw_point_count:2150,
      cleaned_point_count:2103, unit_scale_to_m:.001, storey_elevations_m:[0],
      registration_status:status, registration_pose_observable:supported,
      registration_converged:supported, registration_min_eig_ratio:.1,
      registration_rmse_mm:residual, registration_p95_mm:residual,
      registration_fitness:.8, planes_extracted:3, cylinders_fitted:1, matched_pipes:1,
      ambiguous_cylinders:0, unmatched_cylinders:0, unmatched_design_pipes:[],
    },
    scene:{assets:[], observations:[], point_cloud:[], bounds:{
      min:[0,0,0],max:[10,6,4],center:[5,3,2],radius:7}},
    audit_report:{project_id:"review-plant",design_revision:"R2",engine_version:"0.1.2",
      reviewer_decisions:[], findings:[{
        finding_id:"offset",rule_id:review?"MODE_C_OBSERVABILITY_GATE":"MODE_C_PIPE_LATERAL_OFFSET",
        rule_version:"1",mode:"mode_c",asset_id:"pipe", related_asset_ids:[], design_revision:"R2",
        evidence_ids:["e"], expected_value:tol, observed_value:30, unit:"mm",uncertainty_mm:1,
        location:{x:3,y:4,z:1},disposition:review?"review":"fail",
        summary:review?"Insufficient registration quality":"Pipe exceeds tolerance",cost_impact:null,
      }]},
  }));
}

const actions = () => Array.from(document.querySelectorAll<HTMLButtonElement>(".decision-btn"));
const submit = () => fireEvent.click(screen.getByRole("button",{name:/Run Verification Audit/i}));
async function prepare(scale = "0.001") {
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(reply("demo-id","verified",1));
  vi.stubGlobal("fetch",fetcher);
  render(<App/>);
  await screen.findByText(/demo-id/);
  fireEvent.click(screen.getByRole("button",{name:/Upload Audit Package/i}));
  const ifc = document.querySelector('input[accept=".ifc"]')!;
  fireEvent.change(ifc,{target:{files:[new File(["IFC"],"demo.ifc")]}});
  fireEvent.change(screen.getByTestId("scan-file-input"),{target:{files:[new File(["LAS"],"room.las")]}});
  fireEvent.change(screen.getByTestId("scan-unit-scale-input"),{target:{value:scale}});
  return fetcher;
}

it.each(["underdetermined","failed","no_independent_reference"])(
  "blocks every decision after LAS upload and rerun for %s", async status => {
    const fetcher = await prepare();
    fetcher.mockResolvedValueOnce(reply("scan-id",status));
    submit();
    await screen.findByText(/scan-id/);
    const form = fetcher.mock.calls[1][1]!.body as FormData;
    expect((form.get("scan_file") as File).name).toBe("room.las");
    expect(form.get("unit_scale_to_m")).toBe("0.001");
    expect(actions().map(b => b.disabled)).toEqual([true,true,true]);
    fetcher.mockResolvedValueOnce(reply("rechecked-id",status,null,22));
    fireEvent.change(document.querySelector(".sidebar input[type=range]")!,{target:{value:"22"}});
    await screen.findByText(/rechecked-id/);
    expect(screen.getByTestId("lidar-diagnostic-banner").textContent).toContain(status.toUpperCase());
    expect(actions().map(b=>b.disabled)).toEqual([true,true,true]);
    actions().forEach(b=>fireEvent.click(b));
    expect(fetcher.mock.calls.filter(([url])=>String(url).includes("/decisions"))).toHaveLength(0);
    expect(screen.getByRole("link",{name:/Export Run Excel/i}).getAttribute("href")).toContain("/rechecked-id/");
  });

it.each([1,12])("honors the quality gate for an external residual of %i mm", async residual => {
  const fetcher = await prepare();
  fireEvent.click(screen.getByRole("checkbox",{name:/Pre-registered/i}));
  fireEvent.change(screen.getByTestId("scan-residual-input"),{target:{value:String(residual)}});
  fetcher.mockResolvedValueOnce(reply("external-id","assumed_external",residual));
  submit();
  await screen.findByText(/external-id/);
  const form = fetcher.mock.calls[1][1]!.body as FormData;
  expect(form.get("assume_registered")).toBe("true");
  expect(form.get("registration_residual_mm")).toBe(String(residual));
  expect(actions().map(b=>b.disabled)).toEqual(Array(3).fill(residual > 10));
});

it.each(["0","invalid"])("never silently replaces invalid scale %s with metres", async scale => {
  const fetcher = await prepare(scale);
  fetcher.mockResolvedValueOnce(reply("scan-id","underdetermined"));
  await act(async () => {submit();});
  const sent = fetcher.mock.calls[1]?.[1]?.body as FormData | undefined;
  expect(sent?.get("unit_scale_to_m")).not.toBe("1");
});

it("restores a diagnostic scan after remount instead of silently selecting the demo", async () => {
  const fetcher = await prepare();
  fetcher.mockResolvedValueOnce(reply("scan-id","underdetermined"));
  submit();
  await screen.findByText(/scan-id/);
  cleanup();
  fetcher.mockImplementation(async url => String(url).includes("/runs/scan-id")
    ? reply("scan-id","underdetermined") : reply("demo-id","verified",1));
  render(<App/>);
  await screen.findByText(/demo-id|scan-id/);
  expect(String(fetcher.mock.calls[2][0])).toContain("/runs/scan-id");
  expect(actions().map(b=>b.disabled)).toEqual([true,true,true]);
});
