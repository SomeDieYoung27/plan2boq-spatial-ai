# SiteMaster Drawings-to-BOQ Surgical Reuse Manifest

**Ownership:** Full IP rights to the prior drawings-to-BOQ code in `SiteMaster-Backend` are owned by the author.
**Source Pins Audited:**
* `SiteMaster-Backend` `main` (`c59b2f6`) & `model3d-viewer` (`538d3044`)
* `site-master-web` `model3d-viewer` (`a0980510`)

**Core Rule:** Preserve the **hybrid 2D pipeline** (**Vector / CAD → exact geometry**, **Raster / Scan → ML perception**). Surgically extract **pure-Python, Django-free engineering utilities**; leave all Django ERP plumbing and Indian residential house heuristics (`rooms.py`, toilet/kitchen kits, septic tanks) behind in SiteMaster.

---

## 1. Ported / Ready-to-Port Pure-Python Modules (Zero Django)

| SiteMaster Source | Branch | Destination in `plan2boq-spatial-ai` | Status / Notes |
|---|---|---|---|
| `estimating/engine/` (`engine.py`, `measures.py`, `recipes.py`, `rounding.py`, `rules.py`, `defaults.py`) | `model3d-viewer` | `packages/measurement/src/measurement/engine/` | **Ported now.** Pure Python + Pydantic v2 + Decimal rounding + element-to-row traceability. |
| `estimating/defaults/` (`is1200_default_rules.json`, `default_recipes.json`) | `model3d-viewer` | `packages/measurement/src/measurement/standards/in/` | **Ported now.** Keep IS 1200 explicitly marked as QS-verified starting point alongside future international standards. |
| `estimating/tests/` (`test_engine.py`, `test_structure.py`, `test_finishes.py`) | `model3d-viewer` | `tests/measurement/` | **Ported now** (`unittest.TestCase`, zero Django) and verified passing via `pytest`. |
| `takeoff/graph/schema.py`, `view.py` | `model3d-viewer` | `packages/core_bim/src/core_bim/legacy/` | **Ported now** as legacy import format & measurement projection adapter while we build the strict 3D `DesignGraph`/`ObservationGraph` contract (fixing duplicate IDs, dangling levels, `confidence>1`, silent float defaults, untyped geometry dicts). |
| `takeoff/extractors/units.py` | `model3d-viewer` | `packages/core_bim/src/core_bim/units/` | **Ported now.** Metric + imperial feet-inch parser (`10'-6"`, `9"`, mm, m). |
| `takeoff/model3d/fit.py` + `takeoff/tests/test_services_fit.py` | `model3d-viewer` | `packages/geometry/src/geometry/registration_2d/` + `tests/geometry/` | **Ported now.** Pure NumPy 2D wall similarity fitter (rotation, mirror, scale, least-squares, ambiguity detection). **Rule:** Never apply fitted drawing scale/reflection silently to a metric LiDAR survey. |
| `takeoff/extractors/pdf_vector/` (`loader.py`, `pdfium_loader.py`, `ocr.py`, `region.py`, `dimensions.py`, `scale.py`) + `dxf/loader.py` | `model3d-viewer` | `packages/vision_2d/src/vision_2d/io/` | **Ported now.** Hybrid CAD/PDF foundation (`pypdfium2`, `RapidOCR`, dimension ticks, linear-fit scale voting, `ezdxf`). Preserves exact vector lines for CAD inputs! |
| `takeoff/testing/scans.py` | `model3d-viewer` | `packages/synthetic_gen/src/synthetic_gen/fixtures/` | **Ported now.** Synthetic scan degradation (150–300 DPI, skew ±3°, grey paper, noise). |

---

## 2. Selective Refactor Later (Phases 1–2 — Decouple From Django First)

| SiteMaster Source | Target Phase & Destination | Why Deferred Until Phase 1/2 |
|---|---|---|
| `tools/dwg2dxf/` + `takeoff/extractors/dxf/convert.py` | Phase 2 → `packages/vision_2d/io/` | Remove 1-line `django.conf.settings` dependency (use env vars) when wiring DWG uploads. |
| `takeoff/services/xref.py` + `sheet_index.py` + `test_xref.py` | Phase 1 → `packages/audit_engine/` (Mode B) | Extract duplicate-view MinHash, revision ranking, and size/level conflict rules without Django ORM rows. |
| `takeoff/model3d/build.py`, `ifc.py`, `boq.py` | Phase 1 → reference for `core_bim/` | Use `IfcOpenShell` for IFC4 ingestion + export; keep persistent GlobalId & quantity-link behavior as reference. |
| `estimating/exporters/excel.py` + `estimating/rates/` | Phase 1 → `packages/measurement/exporters/` & `costing/` | Decouple `excel.py` from Django `BOQ` ORM model to accept pure `BoqDraft` + Priced BOM tables. |
| `site-master-web` (`ModelViewer.js`, `model3dUtils.js`, `SheetCanvas.js`, `ModelTab.js`) | Phase 1 → `apps/web/` | Port Three.js viewer & review overlay to React/TS and extend with point-cloud layers & 3-state audit findings. |
| `ai_assistant/evals/` & `takeoff/models.py` (revision/review events) | Phase 4 → `packages/agents_rl/` | Reuse spend-limit & revision-diff patterns only; write clean evaluation harnesses for spatial audits. |

---

## 3. Left Behind Permanently in SiteMaster (Do NOT Copy)

* **All Django ERP & app plumbing:** Organization/tenancy, auth/permissions, CRM, finance/payroll, worker management, procurement, WhatsApp, subscriptions, Django migrations, general chatbot, mobile app infra, `estimating/publish.py`.
* **Residential house 2D heuristics (~6,000+ lines):** `rooms.py`, `plumbing.py` (Indian toilet/kitchen kits), `tank.py` (septic tanks/soak pits), `plan.py` (Darbhanga brick-wall hatching patches), `structure.py`, `mep.py`, `scan.py`, `section.py`, `marks.py`, `background.py`. *(Only revisit if a residential vertical is added later.)*
* **Private customer files:** Never copy real client drawings (Darbhanga, Balarampur, Kisku, Angshuman), private rate books, or credentials into `plan2boq-spatial-ai`.

---

## 4. Real-World CAD Edge Cases to Inject Into `synthetic_gen/`
1. Duplicate floor views (e.g., *Dimension Plan* + *Furniture Plan* double-counting 291 BOQ rows).
2. Unscaled plots & dimension tick span offsets (4–8% length bias on short dimensions).
3. Mixed hatched/unhatched walls & text converted to vector outlines.
4. Services/MEP layouts drawn on an *older* architectural background revision (walls shifted ~1 m, renumbered columns).
5. Cross-sheet elevation disagreements (`+9.900` vs. `+10.000`) & mark size conflicts (`D1` drawn at 3 widths).
6. Classical OpenCV scan false positives (~33% false walls from parallel dimension lines — baseline for `SegFormer-B2`).
7. Multi-plan sheets, rotated pages (90°/270°), and mixed metric/imperial units.
