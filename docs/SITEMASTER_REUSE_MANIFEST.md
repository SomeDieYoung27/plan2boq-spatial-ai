# SiteMaster Drawings-to-BOQ Reuse & Reference Manifest

**Ownership Note:** Full IP rights to the prior drawings-to-BOQ code in `SiteMaster-Backend` are owned by the author.
**Rule:** Do **NOT** fork `SiteMaster-Backend` or pull Django monolith code into `plan2boq-spatial-ai`. Instead, surgically cherry-pick **only pure-Python (zero-Django) utilities** when their target phase begins, and preserve hard-won real-world CAD edge cases as test cases for `synthetic_gen/` and `audit_engine/`.

---

## 1. Surgical Cherry-Pick List (Pure Python, Zero Django — Reuse Directly)

| Source Path in `SiteMaster-Backend` | Git Branch | Target Package Here | Exact Value & How to Adapt |
|---|---|---|---|
| `tools/dwg2dxf/` + `takeoff/extractors/dxf/convert.py` & `loader.py` | `main` / `model3d-viewer` | `packages/vision_2d/io/` | Self-contained MIT C# ACadSharp DWG → DXF converter + ODA fallback + `ezdxf` loader. Essential for real EPC `.dwg` packages. |
| `takeoff/extractors/pdf_vector/pdfium_loader.py` | `main` / `model3d-viewer` | `packages/vision_2d/io/` | Fast `pypdfium2` (Apache/BSD) vector/raster page reader (~30× faster than `pdfplumber` on heavy 100k+ segment engineering sheets). |
| `takeoff/extractors/pdf_vector/ocr.py` | `main` / `model3d-viewer` | `packages/vision_2d/io/` | `RapidOCR` (Apache-2.0) wrapper for CAD exports that convert text/tables to vector outlines. |
| `takeoff/extractors/units.py`, `dimensions.py`, `scale.py` | `main` / `model3d-viewer` | `packages/vision_2d/io/` | Metric + feet-inch parser (`10'-6"`, `9"`, mm, m), dimension tick matcher, and linear-fit span-offset scale voting (`pixels → meters`). |
| `takeoff/model3d/fit.py` | `model3d-viewer` | `packages/vision_2d/` & `packages/audit_engine/` | Pure NumPy 2D least-squares similarity fit (rotation, mirror, scale, translation) aligning services/MEP layouts to architectural/structural backgrounds (~1.5 cm accuracy). Useful for **Mode B cross-sheet alignment**. |
| `estimating/engine/` (`engine.py`, `rules.py`, `recipes.py`, `rounding.py`, `measures.py`) + `estimating/defaults/is1200_default_rules.json` + `estimating/exporters/excel.py` | `main` / `model3d-viewer` | `packages/core_bim/docgen/` | Pure-Python, source-agnostic IS 1200 measurement engine + Indian lakh/crore Excel exporter (`BOQ` + `Measurement Sheet` + `Review Flags`). Refactor input adapter to consume 3D `SpatialGraph` and extend with Archetype A industrial MEP/switchgear/pipe/steel measures & Priced BOM. |
| `takeoff/testing/scans.py` | `model3d-viewer` | `packages/synthetic_gen/` | Synthetic scan degradation pipeline (150–300 DPI, skew ±3°, grey paper, noise) for training `SegFormer-B2` & `RT-DETR`. |
| `takeoff/model3d/preview.html` | `model3d-viewer` | Reference starter for `apps/web/` | Lightweight Three.js viewer setup (color by trust `Measured/Derived/Assumed`, floor slicing, clipping plane, click-to-inspect). |

---

## 2. Reference-Only Patterns (Port the Architecture, Rewrite Cleanly Without Django)

| Source Path in `SiteMaster-Backend` | What to Keep (Conceptually) | Why Rewrite Cleanly |
|---|---|---|
| `takeoff/graph/schema.py` | Provenance wrapper `Q(value, origin, confidence)` and strict separation between extractors and quantity engine. | SiteMaster schema is 2D per-level residential (`wall/room/tank`). `core_bim` needs a **3D-native `SpatialGraph`** with SE(3) poses, `point_cloud_bbox`, `tolerance_mm`, and Data Center / Substation / MEP node classes. |
| `takeoff/services/xref.py` & `sheet_index.py` (`model3d-viewer`) | MinHash duplicate-sheet fingerprinting, revision ranking (`A < B`, `P1 < R0`), cross-sheet conflict taxonomy (level/size/cut/services mismatches). | Coupled to Django `Sheet`/`Element` ORM rows; rewrite cleanly over `SpatialGraph` inside `audit_engine/` Mode B. |
| `estimating/rates/` (`matcher.py`, `analysis.py`, `importer.py`) | Rate library matching (rule → TF-IDF → optional LLM rerank), SFT/CFT/RFT unit conversion, and rate-analysis material rollups. | Adapt cleanly for **Priced BOM** + DSR/SOR/US-RSMeans rate matching in `core_bim/` & `agents_rl/`. |

---

## 3. Leave Behind Completely (Do NOT Copy)

* **All Django monolith plumbing:** `models.py`, `views.py`, `serializers.py`, `urls.py`, `jobs.py`, `migrations/`, `services/persist.py`, `services/ingest.py`, `services/prepare.py`, `estimating/publish.py`.
* **All hand-crafted residential 2D heuristics (~10k lines):** `plan.py`, `rooms.py`, `structure.py`, `mep.py`, `plumbing.py`, `tank.py`, `scan.py`, `section.py`, `marks.py`, `background.py`, residential toilet/kitchen/septic recipes.
* **Hand-written raw STEP IFC writer (`takeoff/model3d/ifc.py`) & `model3d/build.py`:** Replaced by `IfcOpenShell` (`ifcopenshell.api`) in `core_bim/` for full industrial IFC4 compliance + direct mesh tessellation into MuJoCo/Three.js.

---

## 4. Hard-Won Real-World CAD Edge Cases (Inject These Into `synthetic_gen/`!)

From real Indian drawing tests in SiteMaster (`TEST_FINDINGS.md`), inject these exact real-world failure modes into `synthetic_gen/` so `vision_2d/`, `audit_engine/`, and `agents_rl/` master them:

1. **Duplicate Floor / Revision Traps:** Two plans of the same floor (e.g., *Dimension Plan* + *Furniture Plan*, or *Rev 0* + *Rev 1*) uploaded together — naive systems double-count BOQ quantities.
2. **Scale Span Offset & Unscaled Plots:** Drawings plotted to fit paper (no `1:N` title block, or ticks drawn slightly inside dimension ends biasing short spans by 4–8%).
3. **Mixed Wall/Line Styles & Outlined Text:** Hatched vs. unhatched walls on the same sheet; text exported as vector curves requiring OCR; heavy structural sheets with 60k–165k line segments.
4. **Cross-Sheet Revision Drift:** Services/MEP layout drawn on top of an *older* architectural background revision (walls shifted by ~1 m, column grid renumbered, fixtures colliding inside walls).
5. **Cross-Sheet Elevation & Tag Disagreements:** Level marks disagreeing across sheets (e.g., `+9.900` on beam layout vs. `+10.000` on section); same door/window/equipment mark drawn at different dimensions across plans vs. schedules.
6. **Scanned PDF Noise:** Dimension lines paired parallel to wall faces creating ~33% false positives under classical OpenCV tracing (key baseline for `SegFormer-B2` + vector-snapping ablation!).
7. **Multi-Plan Sheets & Rotated Pages:** Multiple plans at different scales on one sheet; pages rotated 90°/270°; mixed metric (`mm`/`m`) and imperial (`10'-6"`, `SFT`/`CFT`) units.
