// Run in apps/web/src/__tests__ with npm test. Network and rendering are mocked.
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import App from "../App";

vi.mock("../components/SpatialViewport", () => ({
  SpatialViewport: ({selectedFinding}: {selectedFinding: {disposition: string} | null}) =>
    <output data-testid="selected">{selectedFinding?.disposition ?? "none"}</output>,
}));

const response = (id: string, tol = 15, scan = true) => new Response(JSON.stringify({
  project_id: "plant", design_revision: "R1", run_id: id, allowed_offset_mm: tol,
  has_observations: scan, has_rates: false, has_boq_lines: false,
  ingest_report: null,
  scene: {assets: [], observations: [], point_cloud: [],
    bounds: {min: [0,0,0], max: [8,8,8], center: [4,4,4], radius: 7}},
  audit_report: {
    project_id: "plant", design_revision: "R1", engine_version: "0.1.2",
    reviewer_decisions: [],
    findings: scan ? [{
      finding_id: "offset", rule_id: "offset", rule_version: "1", mode: "mode_c",
      asset_id: "A", related_asset_ids: [], design_revision: "R1", evidence_ids: ["scan"],
      expected_value: tol, observed_value: 20, unit: "mm", uncertainty_mm: 1,
      location: {x: 1, y: 2, z: 3}, disposition: tol < 20 ? "fail" : "pass",
      summary: "Current rule limit " + tol, cost_impact: null,
    }] : [],
  },
}));
const slider = () => document.querySelector(".sidebar input[type=range]") as HTMLInputElement;
const change = (value: number) => fireEvent.change(slider(), {target: {value: String(value)}});
const excel = () => (screen.getByRole("link", {name:/Export Run Excel/i}) as HTMLAnchorElement).href;

async function start(scan = true) {
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(response("original-run", 15, scan));
  vi.stubGlobal("fetch", fetcher);
  render(<App />);
  await screen.findByText(/original-run/);
  return fetcher;
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("disables the tolerance slider when observations are absent", async () => {
  await start(false);
  expect(slider().disabled).toBe(true);
});

it("ignores the older of two out-of-order responses", async () => {
  const fetcher = await start();
  let resolveFirst!: (r: Response) => void;
  const first = new Promise<Response>(resolve => {resolveFirst = resolve;});
  fetcher.mockReturnValueOnce(first).mockResolvedValueOnce(response("second-run", 26));
  change(22);
  change(26);
  await screen.findByText(/second-run/);
  await act(async () => { resolveFirst(response("first-run", 22)); await first; });
  expect(excel()).toContain("/second-run/");
  expect(slider().value).toBe("26");
});

it("restores the active run's tolerance when a rerun fails", async () => {
  const fetcher = await start();
  fetcher.mockRejectedValueOnce(new Error("Rerun unavailable"));
  change(25);
  await screen.findByText(/Rerun unavailable/);
  expect(excel()).toContain("/original-run/");
  expect(slider().value).toBe("15");
});

it("refreshes or clears a selected failure after its verdict changes", async () => {
  const fetcher = await start();
  fireEvent.click(screen.getByText("Current rule limit 15"));
  expect(screen.getByTestId("selected").textContent).toBe("fail");
  fetcher.mockResolvedValueOnce(response("changed-run", 25));
  change(25);
  await screen.findByText("Current rule limit 25");
  expect(["pass", "none"]).toContain(screen.getByTestId("selected").textContent);
});

it("cannot resubmit a previous IFC from a visibly empty file field", async () => {
  const fetcher = await start();
  const open = () => fireEvent.click(screen.getByRole("button", {name:/Upload Audit Package/i}));
  const submit = () => fireEvent.click(screen.getByRole("button", {name:/Run Verification Audit/i}));
  const file = () => document.querySelector("input[type=file]") as HTMLInputElement;
  open();
  fireEvent.change(file(), {target: {files: [new File(["IFC"], "previous.ifc")]}});
  fetcher.mockResolvedValueOnce(response("uploaded-run"));
  submit();
  await screen.findByText(/uploaded-run/);
  open();
  expect(file().files?.length).toBe(0);
  fetcher.mockResolvedValueOnce(response("wrong-run"));
  await act(async () => { submit(); });
  const uploads = fetcher.mock.calls.flatMap(([, init]) => {
    const file = init?.body instanceof FormData ? init.body.get("ifc_file") : null;
    return file instanceof File ? [file.name] : [];
  });
  expect(uploads).toEqual(["previous.ifc"]);
});
