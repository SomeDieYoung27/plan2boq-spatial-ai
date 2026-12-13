# Independent Phase 1.2 verification

**Decision — Accept the twelve Phase 1.1 reproductions as fixed. Proceed with Phase 2 ingestion and fitting. Hold commercial approval and automatic use of audit findings as ground truth.**

Reviewed [e24023be19b9a178b3a2dcb6aa508d60a55ff33a](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/e24023be19b9a178b3a2dcb6aa508d60a55ff33a) on 13 December 2026. GitHub's main branch and [Actions run 49088116228](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49088116228) both resolved to that SHA at verification. All code locations below refer to this commit.

## What passed

| Check | Independent result |
|---|---|
| GitHub Actions | Both jobs succeeded. Logs confirmed 202 Python tests, 6 Vitest cases, a successful Vite build and a passing CLI gate. |
| Local Python | 202 passed, including the commercial workflow and six Phase 1.2 safeguards. Separate review-only run passed 50/50. One Starlette TestClient deprecation warning. |
| CLI, seed 42 | Exit gate true. Zero IFC validation errors, missing findings or unexpected findings. |
| Local frontend | 6/6 Vitest cases passed. TypeScript and Vite build succeeded. Vite warned about the 749.77 kB minified JS chunk. |
| Test integrity | All four Python files matched their original Git blobs from `2db5d62`, `6e3635e`, `a80bfbe` and `6fcf754`. The original and CI copy of the five React tests both match blob `81cc8861b68e6411d976c08cb7b2c667d3f81491`. |
| Additional checks | Python 11 passed / 9 failed. React 1 passed / 2 failed. The new React test type-checked. These 23 targeted cases include controls and proposed acceptance criteria. Two failures exercise the same ID collision across layers. Their counts do not estimate field performance. |

The original PDF, 100 m shift and conflicting-frame cases are fixed. Explicit mismatches and survey-controlled RGB evidence go to review. A reversed partial scan passes. Identical duplicate frames and evidence survive ingestion and the IFC report reloads correctly. The prior perpendicular-cylinder counterexample and strongly oblique sweep pass. The wrong-class allocation and vanished quarantine row are fixed. The three prior UI transitions pass unchanged.

SQLite recovered the point cloud, input bundle, report and workbook through a fresh store. A rerun received a new ID and tolerance. With two stores sharing one database, writing through the run-specific endpoint correctly updated the original run across stores and left the newer, more expensive run unsigned. These were separate store instances, not a production multi-process load test.

## Fix before commercial decisions

### P0 — An older project endpoint can approve an unseen price

`apps/api/src/spatial_api/app.py:380–400`, `apps/api/src/spatial_api/store.py:latest_run_for_project`

A reviewer reads run A at USD 1,850. A second writer creates run B for the same project and finding at USD 3,700. Posting the original finding ID to `POST /api/v1/projects/{project_id}/decisions` writes an acceptance to **B**. The request contains no expected run or price. This is a new write to the latest run. Automatic carry-forward was fixed, and the current React client uses the safer run endpoint.

Retire the project-scoped write or require the reviewed run ID and reject stale requests. Preserve project history reads. Test with two writers and the same finding ID in both runs.

### P0 — Two valid observations can share a decision key

`packages/audit_engine/src/audit_engine/mode_c.py:378`, `apps/api/src/spatial_api/store.py:AuditRunRecord.finding_fingerprints`, `apps/web/src/App.tsx:57–61`, `apps/web/src/components/AuditPanel.tsx:88–91,198–201`

The pairs (capture `A-B`, observation `C`) and (capture `A`, observation `B-C`) both produce `find-offset-A-B-C`. The Python report contained a PASS and a FAIL under that ID. The fingerprint dictionary can retain only one. In a React test using the same collision, selecting the failure sent the passing finding to the viewport. With unique IDs the control passed.

Generate IDs from unambiguous structured fields, such as a canonical JSON array with a versioned hash. Enforce uniqueness when constructing a report and reject ambiguous decisions for existing reports. Until repaired, block review actions on duplicate IDs.

### P1 — A pending rerun still permits decisions against the earlier report

`apps/web/src/App.tsx:103–123,159–185`, `apps/web/src/components/AuditPanel.tsx:128–146,260–279`

With the 15 → 25 mm rerun deliberately delayed, the panel displayed 25 mm and clicking Accept sent a POST to the 15 mm run. The rollback after an error works. During the request, distinguish draft and committed tolerance and disable decisions until the result commits or rolls back. Keep the export's run and tolerance explicit.

### P1 — Missing quantity becomes a priced zero

`packages/core_bim/src/core_bim/projection.py:144–149`, `packages/audit_engine/src/audit_engine/mode_b.py:184–195,227`

A correctly allocated 10 m pipe with a measurable cylinder reconciled. With an envelope-only pipe and no length claim, the same valid ID matched zero projected rows. The engine reported 10 m excess and **USD 1,850** impact with an empty evidence list. This used a constructed graph accepted by the schema.

Require each allocated asset to have a usable quantity or an explicit unresolved status. Quarantine missing measurements and withhold cost. Test incomplete groups containing both measured and unmeasured pipes.

### P1 — The fully quarantined workbook row labels a per-foot rate as per-metre

`packages/measurement/src/measurement/exporters/excel.py:185–209`

The new row correctly discloses the conflict, reports unknown quantity and withholds the extended amount. On a USD 10/ft rate card, the unit column showed m and Canonical Unit Rate showed **10**. The partly quarantined control showed the correct **32.8084 USD/m**. Convert via the shared pricing service or leave the canonical rate blank with source units supplied separately. The test found a misleading rate, not an overpayment.

## Fix before scoring real scans

### P1 — Mode C can evaluate an offset beyond the design extent

`packages/audit_engine/src/audit_engine/mode_c.py:342–369`, `packages/geometry/src/geometry/distances.py:63–81`

Design x spans 1–11 m. A measured segment spans 10–13 m and drifts from 0 to 30 mm. Only 10–11 m overlaps the design. The maximum lateral offset there is 10 mm, or 12 mm including the fixture's uncertainty. The engine failed the 15 mm limit using **30 mm at x = 13 m**. The finite overlap check succeeds but the distance calculation includes both original endpoints.

Clip to the shared axial interval before evaluating lateral offset, or request review if correspondence is uncertain. Report any actual extension separately. Keep reversed segments and valid short scans in the controls.

### P1 — Missing evidence frame needs an explicit policy

`packages/audit_engine/src/audit_engine/mode_c.py:140–147`

Explicit conflicting frames produced review. Clearing only the LiDAR evidence's coordinate frame allowed **PASS, 0 ± 2 mm** because the observation still supplied one. The test assumes a survey-controlled sign-off needs independently traceable source registration. If the observation frame is authoritative by design, document when inheritance is valid and record that lineage. Otherwise route missing source frames to review.

## Geometry boundaries

* **Mode A threshold.** For two 100 mm radius parallel cylinders with axes 195 mm apart, exact overlap is 5 mm. The solver returned approximately 5.001 mm and the strict greater-than-5 check issued a hard failure displayed as 5.0 mm. At 194 and 196 mm the expected fail and clear controls passed. Compare a certified lower bound against the threshold or review the numerical uncertainty band. See `packages/geometry/src/geometry/intersections.py:208–244` and `packages/audit_engine/src/audit_engine/mode_a.py:292`.
* **Grazing policy.** At exactly 200 mm spacing, Mode A returned no clash finding. Broad-phase overlap must be positive to invoke the solver. This contradicts the stated grazing-to-review policy. If exact tangency is intentionally ignored under the 5 mm rule, document it and adjust this proposed assertion. See `mode_a.py:246–252`.
* **Near-normal IFC sweep.** The original 0.6 transverse direction correctly falls back. A normalized direction with transverse component 0.013 still receives `exact_parametric`. The independent mesh extent check measured −1.3 to 8,001.3 mm along an 8,000 mm cylinder. The fixed cosine cutoff allows a radius-dependent error. Use a dimensional error budget and distinguish approximations from exact primitives. See `packages/core_bim/src/core_bim/ifc_ingest.py:193–196`.

## Practical next gate

Start ingestion, annotation, registration and primitive fitting now. Use independent surveyed geometry or analytic synthetic fixtures for expected outcomes. Fix the ID collision and overlap handling before automatically scoring perception. Close both approval paths, quantity completeness and rate-unit handling before commercial sign-off. Keep all existing regressions unchanged. Add the companion probes to CI after resolving the explicit policy choices.

## Reproduction

I used an isolated Git archive, the existing Python environment and a copy of the installed frontend dependencies. The commands below recreate the checks in a disposable checkout. Set `$review` to the directory containing the two companion tests. Run baseline tests before copying the React probe.

```powershell
uv sync --frozen --dev
uv run pytest -o addopts= -q tests docs/reviews/phase-0 docs/reviews/phase-1 docs/reviews/phase-1.1
uv run python -m audit_engine.cli --out outputs/verify12 --seed 42
Push-Location apps/web
npm.cmd ci
npm.cmd test
npm.cmd run build
Pop-Location
uv run python -m pytest -c pyproject.toml -o addopts= -q "$review\test_phase1_2_independent.py"
Copy-Item -LiteralPath "$review\App.phase12.review.test.tsx" -Destination apps/web/src/__tests__/
Push-Location apps/web
npm.cmd test -- App.phase12.review.test.tsx --reporter=verbose
Pop-Location
```

The new Python tests reuse the prior mesh comparator and IFC author. React tests exercise real application state with mocked fetch and viewport in happy-dom. Real WebGL rendering, Revit interoperability, customer files, measured LiDAR performance and production concurrency remain outside this verification.
