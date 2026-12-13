// Copy under apps/web/src/__tests__ in a disposable checkout. Mock network and WebGL.
import {afterEach, expect, it, vi} from "vitest";
import {act, cleanup, fireEvent, render, screen} from "@testing-library/react";
import App from "../App";

vi.mock("../components/SpatialViewport", () => ({
  SpatialViewport: ({selectedFinding}: {selectedFinding: {summary: string} | null}) =>
    <output data-testid="selected">{selectedFinding?.summary ?? "none"}</output>,
}));

function answer(run: string, duplicate = false, tol = 15) {
  const findings = [0, 40].map((value, i) => ({
    finding_id: !i || duplicate ? "find-offset-A-B-C" : "find-offset-A-B-D",
    rule_id: "MODE_C_PIPE_LATERAL_OFFSET", rule_version: "1", mode: "mode_c",
    asset_id: "pipe1", related_asset_ids: [], design_revision: "R1", evidence_ids: ["scan"],
    expected_value: tol, observed_value: value, unit: "mm", uncertainty_mm: 2,
    location: {x: 1, y: 2, z: 3}, disposition: i ? "fail" : "pass",
    summary: i ? "Second capture failed" : "First capture passed", cost_impact: null,
  }));
  return new Response(JSON.stringify({
    project_id: "plant", design_revision: "R1", run_id: run, allowed_offset_mm: tol,
    has_observations: true, has_rates: false, has_boq_lines: false, ingest_report: null,
    scene: {assets: [], observations: [], point_cloud: [],
      bounds: {min: [0,0,0], max: [8,8,8], center: [4,4,4], radius: 7}},
    audit_report: {project_id: "plant", design_revision: "R1", engine_version: "0.1.2",
      reviewer_decisions: [], findings},
  }));
}

async function start(duplicate = false) {
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(answer("run-before", duplicate));
  vi.stubGlobal("fetch", fetcher);
  render(<App />);
  await screen.findByText(/run-before/);
  return fetcher;
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each([false, true])("clicking a failure cannot select a pass (duplicate IDs %s)", async duplicate => {
  await start(duplicate);
  const failure = screen.queryByText("Second capture failed");
  if (!failure && duplicate) {
    expect(screen.queryAllByRole("button", {name: "Accept"})).toHaveLength(0);
    return;
  }
  fireEvent.click(failure!);
  const selected = screen.getByTestId("selected").textContent;
  expect(selected).toBe("Second capture failed");
});

it("does not approve the old report while displaying an uncommitted limit", async () => {
  const fetcher = await start();
  let finish!: (r: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => {finish = resolve;}));
  const slider = document.querySelector(".sidebar input[type=range]") as HTMLInputElement;
  fireEvent.change(slider, {target: {value: "25"}});
  const accept = screen.queryAllByRole("button", {name: "Accept"})[1];
  fetcher.mockResolvedValueOnce(new Response(JSON.stringify({
    run_id: "run-before", finding_id: "find-offset-A-B-D", decision: "accepted", reviewer_id: "test",
  })));
  if (accept && screen.queryByText("25 mm")) {
    await act(async () => {fireEvent.click(accept);});
  }
  const posts = fetcher.mock.calls.filter(([url]) => String(url).includes("/decisions"));
  await act(async () => {finish(answer("run-after", false, 25));});
  await screen.findByText(/run-after/);
  expect(posts.map(([url]) => String(url))).toEqual([]);
});
