# Phase 2B, Part 1 · Independent engineering review

13 December 2026 · [Reviewed commit 9f138bc](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/9f138bcd7ea3dc4d90128bf066c6b902eeebce9c) · [Actions run 49136899593](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49136899593)

**Decision — Proceed with Item 4 and real public LiDAR ingestion. Hold full sign-off for Items 1–3.** All previous reproductions pass, and the six-site suite is useful for regression testing. Keep the viewer internal and diagnostic. Resolve the registration and approval defects before relying on scan verdicts, and repair identity scoring before publishing accuracy claims.

## Verification record

| Check | Independent result |
|---|---|
| Revision | GitHub main, local checkout and both successful CI jobs matched `9f138bcd7ea3dc4d90128bf066c6b902eeebce9c` at verification. |
| Python | CI and local replay 277/277. Separate local run of review directories 116/116. |
| Integrity | Eight Python review files and two React review files matched the Git blobs at their respective introduction commits. Both runnable frontend copies matched their archived originals. The pre-existing non-review HTTP fixture now supplies a 2 mm external residual. I separately exercised the no-residual branch. |
| Frontend | CI and local Vitest 10/10, including all eight prior React cases. TypeScript and Vite production build passed. |
| Reproducibility | Local offline `uv lock --check` passed. CI uses frozen sync. Seed 42 CLI returned a passing gate, no missing or unexpected findings and zero IFC validation errors. The benchmark CLI succeeded locally and in CI. |
| New probes | Python 19 passed, 10 failed. React 4 passed, 4 failed. New React cases type-checked. Several tests exercise the same issue through different paths. These targeted cases are not a field accuracy estimate. |

The local replay used a Git archive, the existing Python 3.12.10 environment and a copy of installed frontend dependencies. There was one Starlette TestClient deprecation warning and a 754.61 kB minified JS chunk warning. React tests used happy-dom with mocked HTTP and WebGL. FastAPI tests used real multipart requests through TestClient with temporary SQLite stores. No public or customer scans, real browser WebGL, Revit or neural models were evaluated.

## Shipped benchmark replay

| Site | Split | Registration | Matched / design | Known deviations caught / injected |
|---|---|---|---:|---:|
| Chiller plant | Dev | Verified ICP | 3/3 | 1/1 |
| Partial-arc skid | Eval | Verified ICP | 2/2 | 1/1 |
| Dense rack | Eval | External pose | 2/3 | 1/1 |
| Fragmented rack | Eval | External pose | 1/2 | — |
| Floor-only trap | Eval | Underdetermined | 1/1 | Review on 1/1 |
| Distant-wall trap | Eval | Underdetermined | 1/1 | Review on 1/1 |

The scorecard reports 10/10 scanned, 10/12 design, zero wrong assignments and zero false passes on these fixtures. Three observable violations were caught. Two unresolved violations went to review. **The five evaluation sites alone give 7/7 scanned and 7/9 design, with two caught and two reviewed.** The official aggregate pools development and evaluation. Its mean pose error also includes two supplied identity poses with zero error. Only one evaluation site exercises successful automatic registration. Matching an asset on a review-only site does not establish a verified measurement.

The point generator does not reuse the production surface sampler. The scoring path does reuse the production lateral-overlap helper. Separate matching coverage, correct identity, geometric quality and decisive audit coverage. Publish evaluation-only results partitioned by automatic, externally controlled and intentionally unobservable inputs. Retain development cases as controls.

## Findings in priority order

### 1. P0 · A locally observable room can still produce a false PASS

`packages/lidar_3d/src/lidar_3d/registration.py:246–282` and `pipeline.py:275–296`

The local six-degree-of-freedom test correctly rejected a floor, parallel planes, an open corridor and a closed circular cylinder. The cylinder included end caps, so translations were constrained but rotation around its axis was free. A three-plane corner passed.

I then placed a pipe at y = 3.015 m against a design of 2.985 m in a 10 × 6 m room. The scanner faced 180° away from the design orientation. The room structure permits two equivalent corner alignments. Both solutions had a 0.647 mm residual, fitness 1.0 and minimum eigenvalue ratio 0.12719.

| Initialization | Offset reported against 15 mm | Result |
|---|---:|---|
| Default | 1.155 mm | Verified, PASS |
| Correct coarse orientation | 30.823 mm | Verified, FAIL |

This is a discrete symmetry, distinct from a singular local Jacobian. No local rank threshold can choose the right corner by itself. The test requires withholding an ungrounded pass. A documented coarse-pose requirement, surveyed control, an asymmetric landmark or a competing-pose check can satisfy that requirement. If plausible transforms disagree on the verdict, request review. Keep the inspected pipe out of registration.

### 2. P0 · ICP falls back to incompatible normals

`packages/lidar_3d/src/lidar_3d/registration.py:372–386,416–451`

I supplied coincident three-plane point sets with each source normal deliberately orthogonal to its paired target normal. The zero-motion probe correctly returned no support. Automatic ICP reported **1,520 inliers, 0 mm error, fitness 1.0 and observable pose**. This is an isolated kernel test with inconsistent normal inputs.

The iteration applies the compatibility mask only if at least 12 pairs satisfy it. The final stage similarly needs six. Below those counts the distance-only set survives. Always keep the normal filter when normals exist. If too few remain, decline verification. Any relaxed search used to find a candidate pose should have a separate strict final evaluation.

### 3. P0 · Approval restrictions are not enforced consistently

`apps/api/src/spatial_api/app.py:470–537`, `apps/api/src/spatial_api/store.py:283–425`, `apps/web/src/App.tsx:191–203`, `apps/web/src/components/AuditPanel.tsx:111–115,270–272`

* React disabled Accept, Override and Dismiss for `underdetermined`, `failed` and `no_independent_reference` after LAS upload and tolerance rerun. Clicking disabled buttons sent no decision requests. The export link followed the rerun.
* On actual underdetermined uploads, direct decision POSTs returned HTTP 200 and a fresh SQLite read found a saved acceptance. This occurred after upload, after reopening the store, after a rerun and through the sole-project legacy endpoint. The underlying measurement stayed in review. The defect is that an acceptance record can coexist with a UI that forbids it.
* With a 12 mm user-supplied external residual, Mode C explicitly requested review above its 10 mm quality limit. The status remained `assumed_external`. React enabled all three actions and the API stored an acceptance. A 1 mm external control behaved as intended.

Enforce a shared server-side eligibility decision at both write paths, derived from stored registration evidence and the finding. Return the reason to the viewer. If acknowledging a review request is allowed, distinguish acknowledgment from acceptance of a measurement. A supplied residual alone is a declaration, not independent proof of survey control.

### 4. P1 · The benchmark misses an identity swap and credits wrong matches

`benchmarks/perception/lidar_benchmark.py:451–519`, `packages/geometry/src/geometry/distances.py:83–125`

I swapped reference identities while keeping XYZ fixed. This isolates the scorer. Geometrically identical pipes may require tags or independent evidence for identity. The test does not assume an algorithm can recover hidden IDs from XYZ alone.

| Controlled case | Scorer result |
|---|---|
| Parallel 60 mm OD pipes, 80 mm spacing | Both planted wrong assignments counted. |
| Same-axis pipes spanning x = 1–4 m and 6–9 m | Both swapped. Scorer reported zero wrong assignments and 100% scanned recall. |
| Parallel pipes, 350 mm spacing, 30 mm shift, both identities swapped | Two wrong assignments and zero correct recall, yet both violations were credited as caught. |

The lateral comparison can return near zero for disjoint collinear segments. The separate violation loop then checks only the claimed asset ID and disposition. Match fit to reference using an independent finite-support comparison including axial overlap, extent, radius and one-to-one identity. Use the resulting identity mapping for recall, wrong assignments and caught violations. Report a separate metric if any failure alert counts regardless of identity.

### 5. P1 · The dense rack needs a both-visible case

`benchmarks/perception/lidar_benchmark.py:296–360`, `packages/lidar_3d/src/lidar_3d/correspondence.py:130–155`

The shipped adjacent 80 mm neighbor is unscanned. That is a useful check on forced reassignment. With **both** adjacent 60 mm OD pipes visible at 80 mm spacing, the new fixture returned four fitted cylinders for two pipes, four review findings, 15.737 mm axis MAE and 10.233 mm radius MAE. The scorer still reported 100% scanned match recall. The 350 mm control passed. The new probe applies the shipped automatic-site geometry targets to this rack as a proposed quality gate.

Keep both tests. Track false-positive fits, duplicate fragments, dimensional error and review burden alongside recall. Include partial visibility, varied point densities and multiple noise seeds before generalizing.

### 6. P1 · Invalid scale silently becomes metres. Reload drops the selected run.

`apps/web/src/App.tsx:118–120,151–166`, `apps/api/src/spatial_api/app.py:325–341`

The API rejected all eight invalid or nonfinite metadata probes before attempting to parse invalid file bodies. Valid 1 mm and 100 mm boundaries, zero voxel size, millimetre-scale PLY/LAS inputs and diagnostic persistence across restart and rerun passed.

In React, entering either `0` or `invalid` posted `unit_scale_to_m=1` because the component uses `Number(value) || 1.0`. Require finite positive input and show an inline error. Preserve an intentional default only when appropriate.

The backend retains the original scan. The current app fetches the demo on remount. This was a React remount test, not a live browser refresh. Treat scan restoration as a proposed viewer improvement. Store a run ID in the route, fetch the immutable run when present and show an explicit error if recovery fails.

## Next decision

* **Start Item 4 now.** Build vector CAD/PDF extraction with independent drawing annotations, scale and revision lineage, and a held-out 2D benchmark.
* **Start public LiDAR ingestion now.** Capture units, reference system, acquisition metadata, independent control and available identity labels. Separate sites across splits. Use each dataset only for metrics it can support. A scan without matched design or surveyed deviations can still support geometry work.
* **Keep scan sign-off disabled for unverified results.** Prioritize server-side eligibility and strict final support. Add the symmetric-room and swapped-reference cases before using the scorecard to justify autonomous QA or model rewards.

## Reproduce

Use a disposable checkout of 9f138bc and set `$review` to the directory containing the companion files. Run shipped tests before copying the new React file. The Python file reuses earlier raw-cloud helpers and the benchmark's analytical generators. The additional tests include proposed policies and intentionally fail where those policies are unmet.

```powershell
uv sync --frozen --dev
uv lock --check
uv run pytest -o addopts= -q tests docs/reviews/phase-0 docs/reviews/phase-1 docs/reviews/phase-1.1 docs/reviews/phase-1.2 docs/reviews/phase-1.3-and-2a docs/reviews/phase-2a.1
uv run python -m audit_engine.cli --out outputs/ci_sample --seed 42
uv run python -m benchmarks.perception.lidar_benchmark --out outputs/ci_bench
uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase2b_part1_independent.py" --tb=short
Push-Location apps/web
npm.cmd ci
npm.cmd test
npm.cmd run build
Copy-Item -LiteralPath "$review\App.phase2b.review.test.tsx" -Destination src/__tests__/
npm.cmd test -- App.phase2b.review.test.tsx --reporter=verbose
Pop-Location
```
