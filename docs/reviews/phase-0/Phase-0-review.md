# Phase 0 code review

Reviewed [e7e4a93](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/commit/e7e4a9334283090fc8f4842a74f41797e1e3a10c) on private `main`. [GitHub Actions passed](https://github.com/SomeDieYoung27/plan2boq-spatial-ai/actions/runs/48993934392). All 128 existing tests passed locally. The checkout was clean after review.

**Recommendation** — Keep the architecture. Fix the false passes and spatial export before using reports as authoritative engineering evidence or training rewards.

## Reproduced findings in priority order

Paths below are relative to the named Python package under `packages/<name>/src/<name>/`.

| Priority | Location | Reproduction and proposed correction |
|---|---|---|
| High | `audit_engine/mode_b.py:29–53` | Against a 20 m design, submitting two lines of 20 m yields two passes. Two lines of 10 m yield two failures. The entire design total is reused for each line. Match by explicit scope, system, specification and normalized units. Aggregate compatible lines once, preserve source line IDs and flag unknown allocation for review. Compute cost once per reconciled group. |
| High | `audit_engine/mode_b.py:31–53` | Submitting 20 ft against 20 m passes. Unit equality only protects pricing. Convert to canonical units before comparison or reject unsupported units. Avoid comparing unimplemented categories such as slab quantities to a default count of zero. |
| High | `core_bim/projection.py:92–106`, `audit_engine/mode_b.py:25–39` | Give the first of two pipes conflicting 10 m and 12 m claims. Projection quarantines the pipe. A 10 m submission matches the second pipe alone and the entire report passes. Propagate unresolved design quantities into affected reconciliation groups. Show the known subtotal, conflicting claims and evidence. Withhold the final cost until resolved. |
| High | `audit_engine/mode_c.py:102–104,146` | With all uncertainty fields absent, a 14 mm offset passes a 15 mm limit. Missing registration quality can also pass. Require a documented uncertainty and registration basis. Preserve explicit zero for controlled fixtures. Route missing information to review. Define which sensor tiers support metric decisions. |
| High | `core_bim/ifc_io.py:100–171,225–240` | With a child frame translated +5 m, the exported pipe starts at x=1 m instead of x=6 m. Compose local geometry with the frame-to-project transform. Round-trip tests currently check exporter-authored properties. Recover physical placement, orientation, extruded depth and profile dimensions from the IFC representation. Add a rotated frame for both boxes and pipes. |
| High | `core_bim/graph.py:88–112,293–356` | Length claims accept strings such as `"-1"`, `"NaN"`, `"unknown"` and boolean true. A capture from another project also validates. Require strictly typed finite positive values for dimensional properties and consistent units. Validate project identity across the input bundle, graph, revisions and captures. |
| Medium | `geometry/frames.py:144–165,189–192`, `audit_engine/mode_c.py:133–138` | Two named but disconnected frames abort the whole audit. Reject invalid topology on intake or emit a review finding for that observation while preserving other findings. |
| Medium | `core_bim/graph.py:270–277`, `audit_engine/mode_c.py:38–155` | Reusing observation IDs in a second capture creates duplicate finding IDs. Include capture identity in each finding key or enforce global uniqueness. Keep fixture timestamps out of production defaults for observations, evidence and reviewer decisions. |
| Medium | `audit_engine/mode_b.py:127–145` | A 200 mm plan and 150 mm schedule produce expected=150 and observed=200. Sorting by magnitude reverses the source roles. Choose an explicit reference source or represent both claims symmetrically when authority is undecided. |
| Medium | `synthetic_gen/mechanical_room.py:641–670` | The generator emits only Mode B expectations. An isolated 24 ± 3 mm installation defect returns an empty manifest. Store independently specified Mode C expectations, including reviews. Compare the full expected and actual sets with stable identifiers, and check unexpected findings. |

## What the demonstration establishes

Two runs with seed 42 produced identical audit JSON, manifest, IFC summary and PLY hashes. Raw IFC bytes differed. Both exports had five elements and zero reported schema errors. Compare stable asset IDs and independently read geometry for reproducibility. Revit compatibility remains unverified.

The sample produced two passes, one review and three failures. Its expected manifest includes only two failures. The CLI writes the report, manifest, IFC, IFC summary and PLY. It does not persist the input bundle, standalone plan, schedule or submitted BOQ. Save replayable inputs alongside those outputs and keep expected labels separate. Return a failing exit code on validation errors or unexpected results. An intentionally injected defect is a successful test when detected correctly.

Mode C checks synthetic pre-matched cylinders. The generated 1,100-point cloud is a separate output. It does not drive the decisions. Keep this fixture for rule testing and add an independent points-to-observations test when perception work starts.

## Reproduce the proposed tests

Keep the companion file alongside this review. From the repository root in PowerShell, replace the path with its location.

```powershell
.\.venv\Scripts\python.exe -m pytest -c pyproject.toml -q "C:\path\to\test_phase0_review.py"
```

On the reviewed commit, the control passed and 16 targeted cases failed. These cases cover related defects and proposed policy decisions. They do not estimate a real-world failure rate. The tests assume compatible split lines share a quantity pool, the approved plan is the reference for the diameter fixture, and absent metrology metadata requires review. If the product uses a different explicit policy, adjust those expectations while preserving the underlying safeguards.

## Suggested next changes

1. Fix Mode B reconciliation, strict claims and project identity. Add the targeted tests to CI.
2. Fix registration, missing uncertainty, capture identity and transformed IFC geometry. Verify an intentionally moved solid fails the geometry check even when its property set is unchanged.
3. Move shared input types out of `synthetic_gen` so real data and fixtures use the same interface. Declare workspace dependencies, commit a lockfile and test a fresh installation without manual `PYTHONPATH`. Use independent manifests and a replayable CLI before scaling the dataset.
