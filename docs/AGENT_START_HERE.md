# Agent Start Here — Strict Phase 0 Operating Contract

**Read first:** [ROADMAP_AND_ARCHITECTURE.md](ROADMAP_AND_ARCHITECTURE.md) and [SITEMASTER_REUSE_MANIFEST.md](SITEMASTER_REUSE_MANIFEST.md).

---

## STOP AT PHASE 0 (Weeks 1–3)

Do **NOT** download ML weights, train models, create MuJoCo/ROS 2 code, build the web UI, or implement Phase 1–4 packages until the **Phase 0 Exit Gate** passes 100% in `pytest` CI.

**Already ported & verified from SiteMaster (pure Python, zero Django):**
* `packages/core_bim/src/core_bim/legacy/` (`schema.py`, `view.py`) & `units/units.py`
* `packages/measurement/src/measurement/engine/` + `standards/in/` (IS 1200) + `tests/measurement/`
* `packages/geometry/src/geometry/registration_2d/fit.py` + `tests/geometry/`
* `packages/vision_2d/src/vision_2d/io/` (hybrid CAD/PDF loader, OCR, scale, dimensions, DXF loader)
* `packages/synthetic_gen/src/synthetic_gen/fixtures/scans.py`

---

## Phase 0 Implementation Checklist (Data Center Mechanical Room — Chilled-Water Piping Wedge)

### Week 1 — Strict 3-Graph Contract (`packages/core_bim/` & `packages/geometry/`)
1. Define strict, versioned Pydantic v2 contracts separating **`EvidenceStore`**, **`DesignGraph`** (design revision + approved baseline), **`ObservationGraph`** (timestamped observations), and **`AssetIdentityGraph`** (persistent `asset_id` distinct from `observation_id`). Preserve conflicting evidence until resolved.
2. Metres internally, typed 3D geometry primitives, named coordinate frames, explicit SE(3)/Sim(3) transforms in `packages/geometry/`.
3. Property-level **`Evidence`** (`source_type`, `source_id`, `source_revision`, `extraction_method`, `confidence`, `uncertainty_mm`, `coordinate_frame`, `timestamp`, `sheet_ref` / `point_cloud_bbox`, `reviewer_id`). Keep `allowed_tolerance_mm` strictly on the engineering rule, NOT on the evidence.
4. Separate **physical containment** from **logical connectivity** (schematic connection ≠ routed length).
5. Enforce all 5 invariants in unit tests: **reject** duplicate IDs, dangling references, impossible dimensions (`<= 0`), non-finite floats (`NaN`/`Inf`), out-of-range confidence (`<0` or `>1`), and bare floats silently defaulting to `Measured / 1.0`.
6. Implement clean measurement projection into `packages/measurement/`: two drawings of **one** pipe → **one** quantity; two distinct parallel pipes → **two** quantities; ambiguous matches quarantined.

### Week 2 — Independent Synthetic Evidence (`packages/synthetic_gen/`)
* Generate 1 deterministic Data Center mechanical room (fixed seed, stable IDs) containing: slab, 2 chilled-water pipes, valve, pump/equipment envelope, paired plan, schedule, valid `IfcOpenShell` IFC4, submitted BOQ, and noisy synthetic 3D point cloud.
* Make clean design, altered installation, sensor noise, and occlusion independently configurable.
* Store **expected defects in a separate test manifest inaccessible to audit inputs** (no circular self-grading!). Prepare layout-family splits before scaling 10 hand-checked → 50 hard → 500 regression → 5,000+ training scenes.

### Week 3 — Prove Deterministic Checks (`packages/audit_engine/`)
Implement Mode B + narrow Mode C (illustrative test rule: `allowed_tolerance_mm = 15 mm`, inclusive) and pass ALL 8 required test cases + clean negative controls:

| # | Test Scenario | Required Output |
|---|---|---|
| 1 | One 10 m pipe on two sheets, submitted as 20 m | Derive 10 m once; flag 10 m excess linking both sources. |
| 2 | Two distinct 10 m parallel runs, submitted as 20 m | **Pass** quantity check (negative control). |
| 3 | Schedule & active plan disagree on pipe diameter | Flag both claims with their revisions. |
| 4 | Lateral offset `15 mm`, uncertainty `±0 mm` | **Pass** (inclusive limit). |
| 5 | Lateral offset `18 mm`, uncertainty `±5 mm` | **Inconclusive / Review** (`[13, 23]` crosses `15 mm`). |
| 6 | Lateral offset `24 mm`, uncertainty `±3 mm` | **Fail** (`[21, 27]` lower bound > `15 mm`). |
| 7 | Occluded pipe, poor registration, or missing frame | **Review / Rescan** (never mark missing or complete). |
| 8 | New revision replaces an older drawing | Keep prior evidence visible; exclude from active quantities. |

Every `AuditFinding` must include: `rule_id`, `rule_version`, `asset_id`, `design_revision`, `evidence_ids`, `expected_value`, `observed_value`, `unit`, `uncertainty`, `location` (when known), and `disposition` (`pass` / `review` / `fail`). Only attach cost impact when rate source, currency, and date exist.

### Phase 0 Exit Gate
One local command regenerates the sample room + its audit report; `pytest` CI proves schema rejection, quantity parity, defect manifests, clean negative controls, IFC4 round-trip geometry & IDs, and deterministic reproducibility. Record Autodesk Revit import compatibility separately before making any Revit claim.
