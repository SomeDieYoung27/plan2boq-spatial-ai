# Phase 1 review for plan2boq-spatial-ai

**Decision** — Keep the implementation and hold commercial sign-off. The next milestone should be one uploaded project that stays intact through reconciliation, review and export. Phase 2 perception experiments can proceed independently once the input and output contracts are stable.

Reviewed [0f1649e](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/0f1649ebc47d8d3670a371405dde3d99bc78dbc9) on main. [CI passed](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/49010668369). All 169 existing tests passed locally, including the 24 earlier review cases. The seed-42 CLI passed, TypeScript checked cleanly and Vite built the viewer. The CLI still verifies the Phase 0.1 fixture. The repository adds five Phase 1 tests.

## What to fix first

### 1. Preserve the uploaded project throughout the viewer

**High priority** — `apps/web/src/App.tsx:44–54,74–76,105,134`, `apps/web/src/api/client.ts:22–37,61–69`, `apps/api/src/spatial_api/app.py:187–254`.

I exercised the React upload, decision and tolerance handlers in jsdom with recorded FastAPI responses, a mocked network layer and the WebGL viewport stubbed out. Uploading the independent IFC fixture returned project `IND-DC-PLANT-MM` inside the report. The viewer header read `undefined · IFC-REV-1 · 3 assets`. Accept targeted `/projects/undefined/decisions`. The export link targeted the demo workbook for `DC-MECH-CHW-001`. Moving the tolerance slider to 20 mm reloaded that demo.

Return a consistent response for each audit, including an immutable run identifier. Bind all controls to that run. Keep demo loading explicit. Reject stale responses after changing projects. Disable controls that require absent inputs. Add a browser regression that uploads a non-demo project, changes the tolerance, records a decision and checks the workbook's project, revision and quantities.

### 2. Prevent silent quantity errors during IFC ingestion

**High priority** — `packages/core_bim/src/core_bim/ifc_ingest.py:308–355`.

The two straight pipe solids in the fixture measure 8 m and 6 m. In a millimetre project, setting the first IFC length quantity explicitly to 8 metres yielded **6.008 m total**. Giving that same solid a 12,000 mm quantity yielded **18 m total** with no conflict. Both modified IFC files passed schema validation.

Read each quantity's explicit unit before falling back to project units. Keep IFC quantity and geometry claims distinguishable, with element GUID, quantity set and field. If comparable quantities disagree, surface both and withhold a definitive price. Establish an explicit policy for gross, net and centreline lengths.

### 3. Correct geometry before issuing a clash failure

**High priority** — `packages/core_bim/src/core_bim/ifc_ingest.py:96–154,178–210`, `packages/audit_engine/src/audit_engine/mode_a.py:193–245`.

The importer ignored a 600 mm displacement in the swept profile's own 2D placement. The extracted pipe midpoint disagreed with the IfcOpenShell mesh. Compose profile, solid and object placement. Handle all body items or flag the representation as approximate. The fast path currently reads the first item only.

Two coaxial pipes with 100 mm radii and a 50 mm gap produced a **150 mm hard clash**. The segment-distance calculation effectively rounds the ends. Use flat-ended cylinder intersection for straight pipe solids. Use axis-aligned bounding boxes to select candidates, then validate actual intersection or issue a review result. The current box test can overstate collisions for rotated or diagonal geometry.

### 4. Distinguish unverified assets from passes

**High priority** — `apps/api/src/spatial_api/scene.py:61–96` and `packages/audit_engine/src/audit_engine/mode_a.py:226–245`.

With no submitted BOQ lines, no scan observations and no findings, all five visible objects received a pass. Also, a clash assigns one of two asset IDs to the finding. A counterpart can appear green. BOQ findings use line IDs, so a line selection may have no corresponding mesh.

Expose coverage per rule, add a neutral unchecked state and link each finding to all affected assets separately from its line or group ID. Display skipped IFC items and validation issues. Do not automatically treat any uploaded file as an approved baseline.

### 5. Isolate decisions by audit run

**High priority** — `apps/api/src/spatial_api/app.py:45–49,174–177,235–236,260–277`.

I accepted a finding, changed the revision and changed the submitted quantity to 100 m. The new report still contained the earlier acceptance. The in-memory ledger only keys on project ID. Persist decisions against the audit run, evidence revision and finding. Validate that the finding belongs to that run. Retain prior decisions as history without applying them to changed findings.

### 6. Align workbook pricing with the audit

**Medium priority** — `packages/measurement/src/measurement/exporters/excel.py:120–127` and `packages/audit_engine/src/audit_engine/mode_b.py:275–293`.

With a rate of 30.48 per foot, Mode B calculated 1,000 for a 10 m excess. The workbook marked pipe rows unpriced. Share one conversion and pricing function. For 20 m the expected extended amount is 2,000 in the fixture currency. Flag partial quantities explicitly when a group is under review.

## Commercial exit test

The roadmap at `docs/ROADMAP_AND_ARCHITECTURE.md:161` calls for IFC, BOQ and scan evidence through to a discrepancy report with cost impact. The upload API accepts optional BOQ JSON, while the web client submits only the IFC and tolerance. That upload path does not attach scan observations or rates. The separate bundle endpoint can accept assembled data.

1. Load a non-demo IFC, submitted quantities, a rate card and registered synthetic observations for the same assets. Precomputed observations are sufficient for testing Phase 1 integration. Raw scan perception belongs to Phase 2.
2. Include a quantity mismatch, a confirmed clash, a clean pair and an uncertain observation. Verify the expected assets, evidence and costs in the API, viewer and workbook.
3. Reopen the audit, change the revision and confirm that decisions stay with their original run. Run the same workflow on one independently sourced project before making broad interoperability claims.

Also fit the camera and clipping controls to full geometry extents. The current camera, section height and grid are sized for the demo. Validate the actual WebGL rendering on a multi-level file.

## Reproduce the additional checks

From the checkout root, substitute the saved test file path.

```powershell
.\.venv\Scripts\python.exe -m pytest -c pyproject.toml -q "C:\path\to\test_phase1_review.py"
```

Two controls passed and eight targeted cases failed on the reviewed commit. The tests use the repository's independent IFC authoring helper and temporary variants. They assume conflicting comparable lengths should be quarantined and unchecked assets should stay neutral. Equivalent safeguards may require adjusting assertions. No live customer model, Revit import or rendered WebGL session was tested.
