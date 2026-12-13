# Phase 1.1 independent verification

**Decision — Hold full sign-off.** The shipped regression gate passes. Start Phase 2 data collection, ingestion and fitting experiments against independently measured references. Fix the Mode C evidence and correspondence checks before using audit verdicts to score perception, generate training labels or accept field work. Resolve the remaining findings before relying on the commercial workflow for prices or approvals.

Reviewed [SomeDieYoung27/plan2boq-spatial-ai at ef8b4ff](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/ef8b4ffb018994d72a58eb511f84457d443b8d25) on 13 December 2026. Source references below are relative to that commit. I tested an isolated Git archive with the existing local Python and frontend dependencies. The additional tests are separate review artifacts.

## Verification record

| Check | Result |
|---|---|
| GitHub main and [Actions run 49014220770](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49014220770) | Both resolved to `ef8b4ffb018994d72a58eb511f84457d443b8d25` at verification. Both `python-tests` and `web-build` succeeded. |
| Previous review cases | The three test files match the Git blobs from their respective review commits. CI explicitly includes both review directories. All 24 Phase 0/0.1 and 10 Phase 1 cases passed within the 180. |
| Local Python 3.12 | 180 passed, including the commercial workflow. One Starlette TestClient deprecation warning. |
| CLI with seed 42 | Exit gate passed, zero IFC validation errors, no missing or unexpected findings. |
| Local frontend | 1/1 shipped Vitest case passed. `tsc -b && vite build` succeeded. Vite warned about a 749.53 kB minified JS chunk. |
| Additional Python probes | 7 passed, 9 failed across 16 cases. |
| Additional React probes | 2 passed, 3 failed across 5 cases. The new test also type-checked. |

The 21 additional cases are targeted checks with positive controls. Their failure count cannot estimate production accuracy. They include proposed acceptance policies for run recovery, material changes to decisions, invalid evidence and workbook disclosure. An equivalent safe behavior can satisfy these policies even where a test checks one specific response.

## What the patch establishes

The commercial test exercises a separately authored millimetre IFC4 fixture, contractor BOQ, USD/ft rates, synthetic registered observations, tolerance rerun, decision and workbook. The earlier explicit-unit, conflicting-quantity, displaced-profile, coaxial-gap, unchecked-coverage and pricing examples pass. My controls also passed for a rotated and translated rectangular profile, an explicit foot quantity in a millimetre project, an ordinary circular extrusion, a genuine perpendicular intersection, a changed design revision, a valid scan and a partly quarantined BOM. In React, the slider disables without observations and an older rerun response cannot replace a newer one.

## Findings in priority order

### 1. P0 — Two unsupported Mode C passes and an ambiguous coordinate frame

`packages/audit_engine/src/audit_engine/mode_c.py:77–104,238–283`, `packages/geometry/src/geometry/distances.py`, `apps/api/src/spatial_api/app.py:247–276`

* Replacing the observation's scan evidence reference with the active design PDF yielded **PASS, 0 ± 2 mm** against a 15 mm limit.
* Independently, shifting both measured endpoints **100 m along the pipe axis**, with zero overlap with the design segment, produced the same pass. The lateral distance is mathematically zero. The supplied asset association lacks spatial support.
* Uploading two definitions of one scan frame with translations **10 m apart** returned HTTP 200. The merge keeps the first definition and silently skips the other.

Require eligible capture evidence with traceable registration and compatible frames. Check finite overlap and correspondence before evaluating lateral deviation. Use review for ambiguous matches and retain valid partial scans. Reject incompatible duplicate frame or evidence definitions at the upload boundary. Test both input orders. These checks are the first dependency for real LiDAR fitting.

### 2. P0 — A changed financial impact inherits a prior acceptance

`apps/api/src/spatial_api/store.py:20–38,94–117,170–207`

I accepted a 10 m excess at USD 185/m. A different run for the same project and revision at USD 370/m returned the earlier acceptance in its report even though the impact changed from **USD 1,850 to USD 3,700**. The decision still held the earlier run ID. The matcher reads across runs and the fingerprint omits price and rate context. A changed revision correctly isolated the decision.

Default to decisions scoped to the current run. Show eligible earlier decisions as history, with explicit reconfirmation for material changes. If the product deliberately allows carry-forward, specify what is approved and hash canonical inputs including units, cost and currency, rates, affected assets and evidence content. Separate approval of a measurement from approval of a financial impact.

### 3. P1 — Decisions survive reopening the store, runs and exports disappear

`apps/api/src/spatial_api/store.py:55–123`

I opened a second store against the same SQLite file. The reviewer history contained the saved decision. Both the run endpoint and its Excel endpoint returned **404**. SQLite stores decisions while Python dictionaries hold the run and project index. This also affects separate API workers.

Persist the input bundle, report, ingest metadata, tolerance, versions and durable references for large evidence files. Test retrieval and export from a new process and a second worker. Until then, describe runs as process-local and decision history as SQLite-backed.

### 4. P1 — Two geometry cases invalidate the general exactness claim

`packages/core_bim/src/core_bim/ifc_ingest.py:176–209`, `packages/audit_engine/src/audit_engine/mode_a.py:147–184`

**IFC.** I changed a circular extrusion's local direction to (0.6, 0, 0.8). The importer reported zero validation errors and labeled the result `exact_parametric`. IfcOpenShell's world-space mesh projected onto the reported cylinder axis spans **−0.060 to 8.060 m**. The imported flat-ended cylinder spans **0 to 8 m**. Only use that exact primitive for a perpendicular sweep. Preserve the actual mesh or mark the approximation and require review for close calls.

**Mode A.** Two perpendicular, flat-ended cylinders of radius 100 mm produced a **20 mm hard clash** despite being disjoint. In mm, A lies on the x-axis ending at x = 0. B runs along positive y from (80, 80, 140). A shared point must satisfy x ≤ 0 and y ≥ 80. Each cylinder can therefore reach at most 60 mm vertically toward the other at such a point, since √(100² − 80²) = 60. Combined reach is 120 mm, short of 140 mm. Lowering the second axis to 80 mm gives a genuine intersection and the control passes.

Use a validated finite-solid intersection algorithm for the final decision. Axis projections and centerline distance are useful rejection tests. Send unresolved cases to review and report penetration depth only when verified.

### 5. P1 — Invalid BOQ allocation creates a price and full quarantine hides a BOM group

`packages/audit_engine/src/audit_engine/mode_b.py:108–163,198–203,258–276`, `packages/measurement/src/measurement/exporters/excel.py:130–159`

Allocating a 20 m pipe line to a valid **pump** ID matched zero quantity rows. Mode B priced a 20 m excess at **USD 3,700**. Check the allocation's asset class, property and unit compatibility before reconciliation. Reject invalid links or require review and withhold impact.

Changing one of two claims on the only pipe from 10 to 12 m correctly withheld the audit price. The pipe group disappeared from **Priced BOM**. With a second unaffected pipe, the group was visible as `PARTIAL / REVIEW`. Include fully quarantined groups with an explicit review reason, blank price and evidence reference. Distinguish unknown quantity from zero.

### 6. P1 — Three UI transitions can show or submit stale data

`apps/web/src/App.tsx:27–46,78–119,263–268,374`, `apps/web/src/components/SpatialViewport.tsx:300–304`

| Action | Observed | Recommended correction |
|---|---|---|
| Fail a 15 → 25 mm rerun | Slider stayed at 25 mm while Excel targeted the 15 mm run. | Keep draft and committed tolerance separate. Restore the committed value on failure. |
| Select a failure, then rerun so it passes | The panel updated but the viewport still received the old failure object. | Store a finding ID, resolve it from the active report or clear selection. |
| Upload an IFC, reopen the modal, submit with a visibly empty file field | The captured multipart requests sent `previous.ifc` twice. | Clear the file and package state after success or cancellation. Require a visible file selection for a new upload. |

These tests exercise React and request construction in happy-dom with mocked fetch and viewport. They establish which props and files the app supplies. Live browser rendering, real WebGL, Autodesk Revit, customer IFCs and field scans remain unverified.

## Reproduce

Use a disposable checkout of the reviewed commit. In PowerShell set `$review` to the directory holding the two companion test files. Run the shipped suite before adding the React probe to the test directory.

```powershell
uv sync --frozen --dev
uv run pytest -q tests docs/reviews/phase-0 docs/reviews/phase-1
uv run python -m audit_engine.cli --out outputs/verify11 --seed 42
Push-Location apps/web
npm.cmd ci
npm.cmd test
npm.cmd run build
Pop-Location

uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase1_1_independent.py"
Copy-Item -LiteralPath "$review\App.phase11.review.test.tsx" -Destination apps/web/src/__tests__/
Push-Location apps/web
npm.cmd test -- App.phase11.review.test.tsx --reporter=verbose
Pop-Location
```

The Python probes use the repository's IFC fixture author and scan payload helper. Run them from the repository root. For CI, retain the original 34 review cases, include the new Python tests under an explicitly collected path, and use the frontend test directory for the React cases. Keep the passing controls alongside the failure cases.
