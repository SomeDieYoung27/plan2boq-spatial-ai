# Independent Phase 2A.1 verification

13 December 2026 · [SomeDieYoung27/plan2boq-spatial-ai](https://github.com/SomeDieYoung27/plan2boq-spatial-ai)

**Decision — Proceed to Phase 2B.** Phase 1 earns engineering sign-off, including the legacy SQLite approval fix. Phase 2A.1 is ready for an independent multi-site benchmark, an internal diagnostic viewer and parallel 2D perception work. Hold automatic acceptance of raw scan findings, commercial scan certification and use of these verdicts as ground-truth labels. Two registration paths still passed a known 30 mm deviation against a 15 mm tolerance.

## What I verified

| Check | Result |
|---|---|
| [Hardening commit 59f900f](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/59f900f9f997dd4a3eea29cf4fcea5f8579c28a1) → [reviewed commit ca5e959](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/ca5e959d2bdb33f7cabdf570ecaee11d36cd5d23) | Direct parent verified. The second commit changes the CI path and removes the duplicate review copy. GitHub main matched the reviewed SHA at verification. |
| [GitHub Actions 49128891229](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49128891229) | Both jobs succeeded at the exact SHA. Logs showed 255 Python tests, 9 Vitest cases, successful build and passing CLI gate. |
| Review integrity | The seven Python test files and two React files matched their original Git blobs. Both frontend copies matched the archived React originals. CI explicitly collects the canonical phase-1.3-and-2a directory. The 95 Python review cases also passed in a separate local run. |
| Local replay | Python 255/255. Vitest 9/9, including all 8 prior review cases. TypeScript and Vite build passed. Seed 42 CLI gate passed with zero IFC validation errors, missing or unexpected findings. Offline uv lock check passed. CI runs frozen sync. |
| Additional tests | 15 passed and 6 failed across 21 targeted probes. Three failure groups are detailed below. These cases cannot estimate field accuracy. |

The local replay used an isolated Git archive, Python 3.12.10 from the existing environment and a copy of installed frontend dependencies. The Python run reported one Starlette TestClient deprecation warning. Vite warned about a 750.46 kB minified JS chunk. No production files or CI configuration were changed.

## Phase 1 approval integrity

**The legacy concurrent-write defect is closed for this implementation.** The previous interleaving test alone is insufficient now because the endpoint no longer calls the old count method. I exercised the replacement transaction directly through the HTTP endpoint.

1. A reviewer opened the sole USD 1,850 run. I paused the real request immediately after SQLite selected it inside `BEGIN IMMEDIATE`.
2. A different store used a separate database connection to attempt a USD 3,700 run with zero busy timeout. SQLite denied the concurrent write with a lock error.
3. After release, the decision committed against the original ID. The second writer then succeeded. A further unscoped approval returned 409. A fresh store found one decision on the old run and none on the new one.
4. An invalid finding returned 422 and released the lock. A valid follow-up write succeeded. A database without the new LiDAR column upgraded while preserving the saved audit.

The scheduling hook pauses at row deserialization. It does not replace SQLite's locking or the decision implementation. This verifies the previous race and rollback behavior. Production throughput under contention remains unmeasured. For larger scans, consider fetching only run IDs and report fields inside the transaction. The current lookup selects complete run rows and deserializes point-cloud data while holding the writer lock.

Source: `apps/api/src/spatial_api/store.py`, `record_decision_for_sole_project_run`, and `apps/api/src/spatial_api/app.py`, `record_reviewer_decision`.

## Phase 2A fixes that held

* All 25 cases from the previous review passed. This includes the pipe-only self-registration examples, the unsupported 2 mm fallback, the T1/T2 mutation, ambiguous observation construction, the 300 mm fragment case, plane peeling, PLY/LAS discrepancies, empty observation controls and diagnostic persistence.
* The new tests also confirmed rejection of duplicate capture IDs and conflicting reused frame and evidence IDs. An independently supported zero-motion probe preserved the exact input transform and ran zero ICP iterations.
* Millimetre PLY and LAS uploads using `unit_scale_to_m=0.001` both caught the 30 mm deviation. The original 15 mm run failed the deviation and a 40 mm rerun passed it. Both retained identical LiDAR diagnostics after fresh database reads. LAZ was rejected at the HTTP boundary. A negative supplied residual on a matched scan was rejected.

## Findings requiring follow-up

### P0 · Unsupported lateral pose can be labeled verified

`packages/lidar_3d/src/lidar_3d/pipeline.py:156–270` and `registration.py:199–247,321–396`

I generated floor, wall and pipe points analytically without sampling the design model. The designed pipe axis is at y = 2.400 m. Its installed axis is at 2.430 m. Moving the scanner origin by the same 30 mm makes the raw pipe appear at 2.400 m. A floor alone cannot resolve that lateral translation.

| Reference support | Correct behavior | Observed on ca5e959 |
|---|---|---|
| Floor plus two matching perpendicular walls | Detect 30 mm | FAIL at 30.038 mm. ICP recovered 29.749 mm of y translation. |
| Known external 30 mm transform and 1 mm residual | Detect 30 mm | FAIL within 2 mm of truth. |
| Floor alone, ordinary ICP | Withhold verdict | Underdetermined and REVIEW, as expected. |
| Floor alone, assumed pose without an external residual | Withhold verdict | **Verified and PASS at 0.28 ± 1.12 mm.** |
| Floor plus two unrelated distant walls, ordinary ICP | Withhold verdict | **Verified and PASS at 0.28 ± 1.15 mm.** |

The distant walls satisfied the scan's initial normal check. Their nearest design samples were over 15 m away. Neither contributed a single point inside the 0.60 m final search radius. Only the floor constrained the alignment, yet the trimmed RMSE was 0.46 mm and the run was labeled verified. The supplied-pose probe also accepts enough nearby points without checking which pose directions they constrain.

**Correction.** Retain the actual, compatible, trimmed structural correspondences. Check pose observability on that set for both ICP and the zero-motion probe. Use the undamped pose Jacobian with rotational and translational columns, scaled for scene size, and inspect weak directions at the asset being evaluated. Require sufficient independent support for the lateral displacement being certified. When support is inadequate, report the residual as a diagnostic, withhold certifying uncertainty and route Mode C to review. A numerical residual alone cannot establish external survey control.

### P1 · Closely spaced pipes still attract extra fragments

`packages/lidar_3d/src/lidar_3d/correspondence.py:105–160`

I tested two non-overlapping centreline fragments of one pipe. Both fitted segments lie exactly on that design axis. Both design pipes have 60 mm outside diameters. At 300 mm design spacing the extra fragment remains unmatched. At 80 mm spacing the matcher assigns one fragment to the unobserved neighboring pipe, reporting an 80 mm offset without ambiguity. This is a matcher-level test with constructed segments.

The neighbor is 80 mm worse than the preferred match. That exceeds the 40 mm local ambiguity margin but costs less than the 100 mm unmatched penalty. The added assignment columns solve the prior distant case while leaving this interval exposed.

**Correction.** Group compatible collinear fragments or permit disjoint fragments to support one asset. Check competition after assignment and defer an unsupported second choice. Include closely spaced service racks and partially occluded runs in the benchmark.

### P1 · Upload metadata validation is inconsistent with reruns

`apps/api/src/spatial_api/app.py:307–402,413–428`

| Scan upload input | Observed | Expected safeguard |
|---|---|---|
| `unit_scale_to_m=-1` | HTTP 200 and no usable observation | Reject nonpositive or nonfinite scales before processing. |
| `allowed_offset_mm=-1` | HTTP 500 | Return a field-level validation error. |
| `allowed_offset_mm=999` | HTTP 200 and PASS for a 29.986 mm deviation | Use the same tolerance policy on upload and rerun. |

The third probe adopts the existing rerun range of 1–100 mm. A different documented product range is reasonable if applied consistently. Validate these fields before parsing either upload, return 422 for invalid values and avoid creating an audit run. Carry the declared input scale into the viewer's evidence metadata.

## Phase 2B plan

1. **Benchmark now.** Separate sites across development and evaluation. Freeze reference poses and as-built geometry from independent survey control or independently annotated measurements. Keep inspected pipes out of the pose references. Score both automatic ICP and supplied-pose workflows.
2. **Measure false confidence.** Record pose error, matched structural support, recall over all reference assets, wrong-asset rate, false passes on known violations, review rate and end-to-end coverage. Keep unmatched assets in the denominator. Track failures by site, scale, density, visibility and pipe spacing. Keep these generated probes as regression controls.
3. **Open internal diagnostic preview.** Show raw and registered clouds, matched structural surfaces, source scale, supplied versus estimated pose, fit quality, ambiguity and unmatched counts. Keep sign-off and billing disabled for raw scans until the pose issue is fixed. Distinguish diagnostic previews from verified results.
4. **Start 2D perception in parallel.** The remaining issues do not block drawing extraction. Use independent labels for the 2D benchmark too.

This review covers the shipped code and generated test clouds. It does not establish performance on real public or customer scans, live WebGL rendering, Revit interoperability or neural models.

## Replay

Run in a disposable checkout at ca5e959. Set `$review` to the directory containing the companion Python file. The new probes import fixture helpers from the previous review directory and expect the repository root as the working directory.

```powershell
uv sync --frozen --dev
uv lock --check
uv run pytest -o addopts= -q tests docs/reviews/phase-0 docs/reviews/phase-1 docs/reviews/phase-1.1 docs/reviews/phase-1.2 docs/reviews/phase-1.3-and-2a
uv run python -m audit_engine.cli --out outputs/verify --seed 42
uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase2a1_independent.py" --tb=short
Push-Location apps/web
npm.cmd ci
npm.cmd test
npm.cmd run build
Pop-Location
```
