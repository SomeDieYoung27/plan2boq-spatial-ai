# Independent verification of Phase 1.3 and Phase 2A

13 December 2026 · [SomeDieYoung27/plan2boq-spatial-ai](https://github.com/SomeDieYoung27/plan2boq-spatial-ai)

**Phase 1 engineering core — approve for downstream development.** All ten original Phase 1.2 reproductions now pass. One financial approval race remains under a specific concurrent write. Hold commercial approval until the legacy write is made atomic or retired.

**Phase 2A — proceed with internal benchmarks and a diagnostic preview.** Keep automatic scan verdicts and approvals out of the customer workflow for now. A displaced pipe can act as its own registration reference and receive a pass. The ingestion and fitting code is worth keeping. First separate registration quality, fit quality, association confidence and coverage in both the API and the audit gates.

## Verification record

| Check | Result |
|---|---|
| [Phase 1.3 commit](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/a42e86ad8425a7cdb11657b70261a8f59d2b2595) and [run 49089626907](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49089626907) | Exact main SHA matched. Both CI jobs passed. GitHub and local Python 222/222. CLI passed. |
| [Phase 2A commit](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/e35c5b337f2c6e885817a34408c57995c751edbd) and [run 49091163424](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49091163424) | Remote main matched at verification. Both CI jobs passed. GitHub and local Python 230/230, including all eight LiDAR cases. CLI passed. Local offline `uv lock --check` passed. CI uses frozen sync. |
| Review integrity | All five Python files and both React files matched their original Git blobs. The two React copies in the frontend match the originals. Both commits collect all review directories. Separate local Python review run passed 70/70. |
| Frontend | Both CI logs show 9/9 tests including all eight review cases, plus a passing build. Identical web sources across both commits. Local Vitest 9/9 and TypeScript/Vite build passed. |
| New Phase 1.3 probes | 5 passed, 1 failed on each commit. Same six tests executed twice. |
| New Phase 2A probes | 9 passed, 10 failed on e35c5b3. Includes positive controls and repeats of related failure modes. |

I used isolated Git archives, Python 3.12.10, the existing local Python environment and a copy of the installed frontend dependencies. One Starlette TestClient deprecation warning and a 750.46 kB minified JS chunk warning were nonblocking. These 25 additional cases are targeted engineering checks. Their pass rate cannot estimate field accuracy. No customer files, public dataset benchmark, live WebGL, Revit import or neural models were validated.

## Phase 1.3 closeout

| Phase 1.2 finding | Recheck |
|---|---|
| Project-level write targets unseen price | Original two-run case returns 409. Explicit run ID and single-run legacy behavior work. Concurrent exception below. |
| Finding ID collision | Structured Mode C identifiers separate the original pairs. Duplicate report validation and viewer cases pass. |
| Pending tolerance approval | Original React probe passes. |
| Allocated but unmeasured pipe | Withheld impact and review pass. |
| Fully quarantined USD/ft | Canonical conversion and disclosure pass. |
| Overhanging scan | Original overlap-only case passes. |
| Missing survey evidence frame | Routes to review. |
| Strict 5 mm threshold | Original boundary and adjacent controls pass. |
| Grazing contact | Original tangency case routes to review. |
| Slightly oblique sweep | Previous 1.3 mm discrepancy is caught by the 0.5 mm budget. |

### P0 · Legacy approval can still race a concurrent run

`apps/api/src/spatial_api/app.py:479–517` on e35c5b3, function `record_reviewer_decision` on both commits.

A reviewer sees run A for USD 1,850. The endpoint counts one run. Before it fetches the latest run, another writer publishes B for USD 3,700. The same finding ID exists on both runs. The request succeeds against B. I reproduced this on both commits by inserting a real second SQLite write between the two reads. The interleaving is deterministic. It establishes reachability, not how often it occurs.

**Fix first.** Require the reviewed run ID for writes, or read up to two IDs in one SQLite snapshot and pin the sole returned ID. If enforcing single-run status through commit, perform selection and insertion in a single transaction. Never reselect the latest after counting. Keep the explicit ID, foreign project, single-run and multi-run controls. The normal run-specific viewer path passed its existing tests.

## Phase 2A findings

### P0 · The target pipe can absorb its own installation error

`packages/lidar_3d/src/lidar_3d/registration.py:146–198` and `pipeline.py:169–205,245–302`.

The structural sampler includes pipes when there are no other surfaces, even with `include_pipes=False`. With one design pipe, one independently generated raw scan, no initial pose and default ICP, I obtained the following results.

| Injected transverse shift | Observed by Mode C | Disposition at 15 mm |
|---|---|---|
| 30 mm | 0.42 ± 1.43 mm | PASS |
| 300 mm | 0.57 ± 1.45 mm | PASS |

These scenes cannot distinguish scanner pose from target displacement. The correct result is insufficient registration evidence. A low residual after aligning the inspected asset to itself cannot establish installation accuracy.

**Fix.** Use independent reference geometry or documented external control. Require sufficient independent constraints on the displacement being checked. Assess the undamped registration Jacobian's rank and conditioning, spatial spread and support, final convergence and residuals. A single floor leaves in-plane motion unconstrained. Preserve the fitted geometry for display and return review or decline registration when the transform is underdetermined.

### P0 · Failed registration is replaced with apparent survey precision

`pipeline.py:134–168,245–300`, `registration.py:313–344`.

With `assume_registered=True`, no supplied residual and no valid near-surface support in the probe, the code substitutes 2 mm, floors fitness at 0.5 and sets convergence true. A 300 mm shifted pipe received a definitive 300.07 ± 2.24 mm FAIL. The sign happened to agree with the injected error, but the claimed uncertainty was unsupported. A one-step ICP probe can also measure the updated pose even though the assumed transform is retained.

All matched scans are labeled `survey_controlled`. Explicit residual controls at 1 and 12 mm correctly produced pass and review, respectively. The problem is how those values and provenance are established. Multiplying radial fit error by a coverage factor and combining it with trimmed ICP RMSE is a heuristic. It does not establish calibrated uncertainty in the fitted centreline or the pose. The occlusion formula is capped at 0.4, so it cannot by itself exceed the default 0.5 review threshold.

**Fix.** Store unknown residuals as unknown. Measure quality at the transform actually used. Record registration method, control source, sensor tier and fit support separately. Permit decisive verdicts only with adequate evidence. Calibrate error bounds against independent reference measurements before calling them one-sigma estimates.

### P0 · A second capture can change the first capture's verdict

`pipeline.py:76–86,334–350`.

I appended T2 to the returned T1 graph with a new capture ID and a 40 mm change to the scan transform. Both calls used the default frame and evidence IDs. The merge replaced T1's frame and evidence. Re-evaluating the original T1 finding in the combined graph changed it from **0.449 mm PASS to 40.071 mm FAIL**. This affects reuse of the pipeline on an existing graph. The separate single-upload HTTP runs were not shown to overwrite each other.

**Fix.** Use immutable capture-specific frame and evidence IDs, retain source identity and acquisition time, and reject conflicting reuse. Test that earlier observations, coordinates, evidence and findings remain unchanged after appending another capture.

### P1 · Ambiguous correspondence stops before review

`pipeline.py:305–326`, `packages/core_bim/src/core_bim/graph.py:262–303`.

A fitted pipe midway between two parallel designs 300 mm apart enters the ambiguous branch. The pipeline supplies `is_ambiguous=True` to a strict Pydantic model where it is a computed property. Validation fails with `extra_forbidden`. The endpoint catches pipeline exceptions as 422. The shipped matcher-only test ends before this conversion.

**Fix.** Supply the candidate IDs and leave the match unset. Let the property derive ambiguity. Verify the full path through Mode C, scene, saved run and workbook.

### P1 · Assignment forces a second design match for one fragmented pipe

`packages/lidar_3d/src/lidar_3d/correspondence.py:89–160`.

Two disjoint axial fragments on one centreline both preferred the same design pipe. A second parallel design was 300 mm away. The assignment gave the second fragment to the distant design at about 300.37 mm because every feasible row was forced into the assignment. This was a matcher-level test built from an independently fitted cylinder.

**Fix.** Add explicit unmatched alternatives with defensible costs, consider joining compatible non-overlapping fragments, and flag near-ties or competing fits after global assignment. A search radius is not sufficient evidence of identity.

### P1 · Plane removal and small coordinate changes can erase a measurable pipe

`pipeline.py:111–130,219–240`, `packages/lidar_3d/src/lidar_3d/fitting.py:66–154,180–186`.

* The isolated fitter recovered both full and 90° arcs to within 2 mm on the constructed clouds. In the full 90° pipeline, two planes took 748 and 107 of 856 cleaned points. No cylinder remained.
* With the same 2,150-point scene and an explicit 1 mm registration residual, binary PLY produced the expected 30 mm failure. LAS produced HTTP 200, zero fitted cylinders and no Mode C finding. Maximum coordinate difference after reading was below 0.05 mm. Both decoded pipe subsets fitted successfully on their own. This localizes the discrepancy to the combined processing path. It does not establish a LAS reader bug.

**Fix.** Test planar support in two dimensions, normal spread and curvature before permanently discarding points. Compare plane and cylinder explanations on marginal patches. Track per-stage point counts and missed-design coverage. Add input-order, voxel-origin, quantization and partial-arc tests. The nonlinear solver currently uses SciPy `method="trf"` (bounded trust-region reflective). Update the Levenberg–Marquardt description.

### P1 · Upload diagnostics disappear and empty captures enable controls

`apps/api/src/spatial_api/app.py:69–85,307–428` and `apps/api/src/spatial_api/store.py`.

The initial upload appends `lidar_report` after saving the run. Reopening the database and retrieving the run, or rerunning it at a new tolerance, returned no LiDAR report. A cloud shifted 100 m away produced zero fitness, no convergence, no fitted cylinders and no false PASS. Yet the payload returned `has_observations=true` because the outer capture list was nonempty.

**Fix.** Persist registration, fit, ambiguity and coverage diagnostics with the immutable run and propagate them on tolerance-only reruns. Distinguish scan present, observation present, audit eligible and review required. Base the observation flag on actual nested observations. Give a failed registration an explicit reason and keep approval controls unavailable.

## Next release and benchmark

1. Fix the legacy write, self-registration, unsupported precision and capture reuse first. Keep run-specific decision writes.
2. Connect an internal preview once the UI can show registration failure, ambiguous matches, unmatched design pipes and zero-observation states. Keep price approval and automatic acceptance disabled for unverified scans.
3. Start benchmark preparation now. Split by site, freeze independent transforms and geometry, then measure pose error, cylinder recall, radius/axis error, assignment accuracy, false passes and review rate. Include missed assets in the denominator. Compare matched-only metrics with end-to-end coverage. Report raw point count, timing and peak memory.
4. The upload route accepts PLY, LAS, LAZ, XYZ and PTS. The local environment had no available laspy LAZ backend. The optional E57 reader is outside this route. Add explicit scan units and a documented coordinate frame before accepting varied datasets. The loader supports a scale factor that the upload form does not expose. Avoid making support claims for untested formats.

## Replay

Set `$review` to the directory containing the two companion files. From the root of a disposable checkout of e35c5b3, run the following PowerShell commands. On a42e86a run only the shipped suite and Phase 1.3 probes. The new probes intentionally fail on the findings above.

```powershell
uv sync --frozen --dev
uv lock --check
uv run pytest -o addopts= -q tests docs/reviews/phase-0 docs/reviews/phase-1 docs/reviews/phase-1.1 docs/reviews/phase-1.2
uv run python -m audit_engine.cli --out outputs/verify --seed 42
uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase1_3_independent.py"
uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase2a_independent.py"
Push-Location apps/web
npm.cmd ci
npm.cmd test
npm.cmd run build
Pop-Location
```

The new tests use generated metre-scale points, seed 441 for pipes and 51 for the floor, and reuse the repository's independent IFC author for the HTTP tests. No downloaded datasets or model weights are required.
