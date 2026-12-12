# Upgraded Master Architecture, Merged Roadmap & Engineering Context (v2)

> **Read this entire document before writing code.**
> This v2 master specification merges the full Spatial AI / Verification / Embodied Inspection vision with the 10 critical architectural upgrades from our SiteMaster engineering audit (3-graph separation, metrology uncertainty vs. tolerance, first-class `geometry/` & `measurement/` packages, hybrid Vector+ML perception, early IFC ingestion, 3-tier video accuracy, non-circular evaluation, and Data Center chilled-water piping Wedge #1).

---

## 1. Positioning, Target Assets & Wedge #1

* **Long-Term Identity:** *Spatial verification infrastructure for the built world.*
* **Customer-Facing Proposition:** *We compare engineering designs, contractor quantities, and installed physical assets to find costly discrepancies before handover.*
* **Target Asset Class (Archetype A — Fixed Physical Assets):** Data Centers, Grid Substations / BESS, Renewable & Industrial EPCs (US / UAE / EU + Tier-1 Indian megaprojects).
* **Lifecycle Flows (Flows 2–4):**
  * **Flow 2 (Detailed Engineering & BOQ):** Drawing vs. Code compliance, Cross-Sheet & Schedule vs. BOQ reconciliation, IFC4 & document generation.
  * **Flow 3 (Construction As-Built QA):** Design vs. As-Built LiDAR/Scan tolerance verification + percentage-complete billing certification.
  * **Flow 4 (Autonomous O&M Inspection):** Temporal `T1 vs. T2` drift/damage detection + closed-loop Site-to-Sim robotic inspection.
* **Wedge #1 (Start Narrow & Deep — Data Center Mechanical Rooms & Chilled-Water Piping):**
  * Initial elements: straight pipe runs, elbows/junctions, valves, pumps, equipment envelopes, slab & wall penetrations, pipe length/diameter schedules, and installation deviations.
  * Spans all three flows cleanly: **Flow 2** (drawing, schedule & BOQ reconciliation) → **Flow 3** (installed pipe position & quantity verification) → **Flow 4** (repeated inspection & drift detection).
  * Once proven, expand to electrical rooms, cable trays, switchgear/transformers, substations, and BESS facilities.

---

## 2. Core Architectural Upgrades (Non-Negotiable Foundations)

### 2.1 Separate Design, Physical Reality & Evidence (3-Graph Model)
Never collapse designed intent and observed reality into one mutable graph. Keep three distinct representations backed by an immutable `EvidenceStore`:

```text
Evidence Store (PDF / CAD / IFC / LiDAR / RGB)
        │
        ├──────────────────────────────┐
        ▼                              ▼
  DesignGraph                  ObservationGraph
  (What should exist:          (What was observed at
   design rev + baseline)       timestamp T + sensor)
        │                              │
        └──────────────┬───────────────┘
                       ▼
                Reconciliation
          (geometry/ + uncertainty)
                       ▼
             Asset Identity Graph
        (persistent asset_id ↔ claims)
        │                              │
        ▼                              ▼
   AuditReport                    BOQ / BOM / Docs
```

* Retain both `design_position` and every timestamped `observed_position` permanently with links to their raw evidence.
* Separate **physical containment** (room/slab/rack) from **logical connectivity** (schematic P&ID/SLD port connections establish *what* connects without asserting physical pipe route or length).

### 2.2 Metrology Discipline: Uncertainty ≠ Tolerance (3-State Verdict)
Every property claim carries explicit **`Evidence`** (`source_type`, `source_id`, `source_revision`, `extraction_method`, `confidence ∈ [0,1]`, `uncertainty_mm`, `coordinate_frame`, `timestamp`, `sheet_ref` / `point_cloud_bbox`, `reviewer_id`), while **`allowed_tolerance_mm`** lives on the engineering rule.

Illustrative rule (`allowed_tolerance_mm = 15 mm`, inclusive):

| Observed Deviation | Measurement Uncertainty | Interval | Verdict |
|---|---|---|---|
| `8 mm` | `±2 mm` | `[6, 10]` | **Pass** |
| `15 mm` | `±0 mm` | `[15, 15]` | **Pass** (inclusive limit) |
| `14 mm` | `±4 mm` | `[10, 18]` | **Review / Inconclusive** (crosses 15 mm) |
| `18 mm` | `±5 mm` | `[13, 23]` | **Review / Inconclusive** (crosses 15 mm) |
| `24 mm` | `±3 mm` | `[21, 27]` | **Fail** (lower bound > 15 mm) |
| Occluded / poor registration / missing frame | — | — | **Review / Rescan** (never mark missing or complete) |

> **Commitment:** Replace "zero hallucination" marketing claims with **reproducible calculations, traceable evidence, and explicit uncertainty bounds**.

### 2.3 Strict Schema Invariants (Fixing All 5 SiteMaster Schema Weaknesses)
The new `core_bim` Pydantic v2 contract MUST strictly reject:
1. Duplicate asset / observation / evidence IDs (no silent overwrites).
2. Dangling references (e.g., element pointing to nonexistent level, host, or evidence ID).
3. Out-of-range confidence (`confidence < 0.0` or `confidence > 1.0`), non-finite floats (`NaN`/`Inf`), or impossible dimensions (`<= 0`).
4. Silent defaults on bare floats (never auto-upgrade a raw number to `Measured, confidence=1.0`).
5. Untyped `dict` geometry (all geometry uses strict typed 2D/3D primitives with explicit named coordinate frames & transforms).

### 2.4 Hybrid 2D Perception Pipeline (Never Throw Away Exact CAD Vectors)
```text
Engineering Drawing (PDF / DWG / DXF)
                 │
       Document Classification
       ┌─────────┴─────────┐
       ▼                   ▼
  Vector / CAD       Raster / Scan
  (Exact geometry)   (ML Perception: SegFormer, RT-DETR, Qwen2.5-VL)
       └─────────┬─────────┘
                 ▼
       Geometric Reconciliation (Vector Snapping + Scale Calibration)
                 ▼
       Evidence Store → DesignGraph
```
* Preserve exact vector coordinates when CAD lines exist; use ML for semantic labeling, symbol detection, schedule reading, and messy scans — with classical extraction serving as the baseline every ML model must beat.

### 2.5 Three Accuracy Tiers for Monocular RGB Video (`VGGT` / `LingBot-Map`)
Because monocular video suffers from scale drift over long trajectories, govern usage by explicit accuracy tiers:
* **Tier 1 — Visual (Ordinary RGB walkthrough):** Asset discovery, visual review, approximate 3D reconstruction.
* **Tier 2 — Calibrated (RGB + independently verified metric references):** Validated dimensional screening only.
* **Tier 3 — Survey-Controlled (Registered LiDAR with independently checked accuracy):** Tolerance-based mm/cm engineering review.
* *Licensing check:* Verify VGGT's commercially permitted checkpoint vs. original non-commercial weights before any commercial deployment.

---

## 3. Monorepo Package Architecture & Dependency Direction

```text
core_bim + geometry
        │
  ┌─────┼─────────────┐
  ▼     ▼             ▼
vision_2d  lidar_3d  synthetic_gen
  └─────┼─────────────┘
        ▼
  Spatial Evidence (DesignGraph + ObservationGraph)
  ┌─────┴─────────────┐
  ▼                   ▼
measurement      audit_engine
  └─────┬─────────────┘
        ▼
  apps/api (FastAPI) + apps/web (React/TS + Three.js)
  ┌─────┴─────────────┐
  ▼                   ▼
agents_rl        sim_robotics
```

* **`packages/core_bim/`:** Strict Pydantic v2 `DesignGraph`, `ObservationGraph`, `AssetIdentityGraph`, `EvidenceStore`, `units/` (ported from SiteMaster), `IfcOpenShell` IFC4 **ingestion + export** (verified in BlenderBIM & Revit), `legacy/` SiteMaster schema adapter, and document generation (One-Click BOQ, Priced BOM, Door/Struct/Equipment/Valve/Pipe/Steel/Switchgear Schedules, 2D DXF/PDF redlines).
* **`packages/geometry/`:** Pure spatial math (`frames/`, `transforms/` SE(3) & Sim(3), `primitives/` planes/cylinders/boxes, `registration_2d/` ported `fit.py`, `registration_3d/` FGR/ICP, `intersections/`, `distances/` point-to-mesh, `uncertainty/`, `visibility/` occlusion, `correspondence/`). Independent of PyTorch, ROS, Django, FastAPI.
* **`packages/measurement/`:** Pure-Python BOQ/BOM calculation engine (ported from SiteMaster `estimating/engine/`, IS 1200 `standards/in/` + extensible international standards, Decimal rounding, recipes, element-to-row traceability, Excel export).
* **`packages/synthetic_gen/`:** Procedural Archetype A facility generator (starting with Data Center mechanical room + chilled-water piping) outputting clean design, altered installation, noisy LiDAR, 2D plans/scans (`scans.py`), IFC4, submitted BOQ, and a **separate expected-defect manifest inaccessible to audit inputs**.
* **`packages/vision_2d/`:** Hybrid CAD/PDF I/O (`pypdfium2`, `ezdxf`, MIT `dwg2dxf`, `RapidOCR`, `dimensions`, `scale`) + `SegFormer-B2` (Dice+Focal, ONNX INT8) + `RT-DETR` (`FloorPlanCAD` + `PID2Graph` + SLD/MEP) + `Qwen2.5-VL` QLoRA (schedules/legends) + Mach9 uncertainty active learning loop.
* **`packages/lidar_3d/`:** `Open3D` + `laspy` + `pye57` ingestion, voxelization, SOR, elevation slicing, FGR+ICP registration, `PointTransformerV3`/`Sonata` 3D segmentation, RANSAC plane/cylinder fitting, `VGGT`/`LingBot-Map` windowed video-to-3D, and scan-vs-plan / `T1 vs. T2` delta extraction.
* **`packages/audit_engine/`:** Deterministic 4-mode verification engine (**Mode A:** Code clearances/setbacks/clashes; **Mode B:** Cross-sheet, revision, duplicate-view & BOQ consistency; **Mode C:** Design vs. As-Built LiDAR tolerance diff + % complete billing certification; **Mode D:** Temporal `T1 vs. T2` drift/degradation) producing `AuditReport` with 3-state `Pass / Review / Fail` verdicts and rule/version/evidence traceability.
* **`packages/agents_rl/`:** Custom `OpenEnv` (`TakeoffEnv` + `AuditEnv`) + all 5 Hugging Face `TRL` post-training steps (**1. SFT on verified tool traces** with completion-only loss + SARM trajectory filtering → **2. Distillation** via `DistillationTrainer` on teacher token distributions vs. sequence SFT → **3–4. GRPO** with deterministic 0/1 rewards from **independent ground truth**, avoiding circular self-grading + optional 4B/4-bit 8B VLM verifier → **5. Reproducible Eval Harness** gated against deterministic, frontier-API, and open-weight baselines).
* **`packages/sim_robotics/`:** `core_bim` / `LingBot-Map` mesh export → single high-quality **MuJoCo / `mjlab`** inspection facility + **ROS 2** bridge + SE(3) frames + RRT/A\* waypoint planner + off-the-shelf mobile rover/quadruped/drone carrying virtual LiDAR → live closed-loop `lidar_3d/` → `audit_engine/` Mode C → Three.js deviation highlights (plus sim-to-real validation on a recorded real sensor dataset).

---

## 4. Explicit Scope Cuts *(Reject Strictly Before Mid-2027)*

1. **NO humanoid locomotion / whole-body control** (`Unitree G1`, `SONIC`, `AMP`, `HUSKY`, `SuperMimic`).
2. **NO pixel-prediction video world models** (`DreamZero`, `Cosmos Policy`, `EgoWM`).
3. **NO human teleop / manipulation VLAs or physical arms** (`SmolVLA` tabletop, `EgoScale`, `SO-100/101`, `HIL-SERL`; keep `π0.5`, `MolmoAct 2`, `InternVLA-M1` read-only literacy only).
4. **NO AGPL/GPL core dependencies:** No `PyMuPDF` (AGPL), no `Ultralytics` (AGPL), no `LibreDWG` (GPL). Permissive commercial-safe licenses only (`pypdfium2`, `ezdxf`, `ACadSharp`, `IfcOpenShell` LGPL, `Open3D` MIT, `laspy` BSD, `pye57` MIT, `SegFormer`/`RT-DETR`/`RF-DETR`/`Qwen2.5-VL`/`TRL` Apache-2.0, `PointTransformerV3`/`Sonata` MIT/Apache-2.0).

---

## 5. Hardware Guardrails & Compute Split

| Environment | Hardware | Assigned Workloads | Guardrails |
|---|---|---|---|
| **Local Dev & Debug (₹0/hr)** | **RTX 4060 Ti (8 GB VRAM)** | `core_bim`, `geometry`, `measurement`, `synthetic_gen`, `audit_engine`, `SegFormer` ONNX INT8, `Open3D`/RANSAC, single-scene `MuJoCo` + ROS 2, `pytest`/Playwright CI, `LingBot-Map` short experiments. | Treat `LingBot-Map` on 8 GB as an experiment (measure peak VRAM/latency with memory-reduction flags first); start MuJoCo with **1 high-quality inspection scene** (cap `mjlab` at `1024–2048` only if/when parallelizing); VLM verifier strictly **4B / 4-bit**. |
| **Free Cloud Burst (₹0)** | **Kaggle `2× T4` (32 GB, 30 hrs/wk)** + **HF Spaces** + **W&B Free** | Prototyping, mid-size CV/SFT runs, live public demos, experiment tracking. | Thin 10-line repo launchers only (`python scripts/train.py --config ...`). |
| **Rented Cloud GPU** | **24 GB+ (RTX 4090 / L4 / A10G / A100)** via RunPod / Vast.ai | `Qwen2.5-VL` QLoRA, `PointTransformerV3`, `RT-DETR` full epochs, SFT / Distillation / GRPO runs. | Treat 24 GB GRPO as model/sequence/rollout-dependent (profile memory before full run; rent 40/80 GB A100 burst if multi-turn rollouts exceed 24 GB). |

---

## 6. Revised Roadmap to June 2027 (26 Weeks, Customer Discovery Starting Phase 0)

| Phase | Weeks | Concrete Deliverables & Exit Gates |
|---|---|---|
| **Phase 0: Foundation & Contracts** *(STOP HERE FIRST!)* | **Weeks 1–3** | Extract verified SiteMaster logic (`measurement/`, `geometry/registration_2d/`, `core_bim/units/`, `core_bim/legacy/`), build strict 3-graph Pydantic v2 contract (fixing all 5 schema probes), generate 1 hand-checked Data Center mechanical room (slab, 2 chilled-water pipes, valve, equipment, plan, schedule, IFC4, BOQ, noisy 3D points + separate defect manifest), prove all 8 deterministic Mode B + narrow Mode C tests in `pytest` CI. *Begin EPC customer discovery immediately.* |
| **Phase 1: Commercial MVP (No ML Yet)** | **Weeks 4–7** | **`IfcOpenShell` IFC4 ingestion + round-trip validation**, BOQ & Priced BOM reconciliation, full Mode B cross-sheet/revision/duplicate audit, Mode A basic code clearances, FastAPI + Three.js evidence & deviation viewer (`apps/api`, `apps/web`). *Exit gate: Existing IFC + BOQ + Synthetic/Real Scan → Discrepancy Report + Cost Impact.* |
| **Phase 2: Spatial Perception (LiDAR + Hybrid 2D)** | **Weeks 8–12** | `lidar_3d` (Open3D FGR/ICP, `PointTransformerV3`/`Sonata`, RANSAC plane/cylinder fitting, Design-vs-Scan Mode C & `T1 vs. T2` Mode D, `VGGT`/`LingBot-Map` tiered benchmark) + targeted `vision_2d` (Hybrid Vector CAD + `SegFormer-B2` ONNX INT8 + `RT-DETR` + `Qwen2.5-VL` QLoRA + Mach9 active-learning curve). *Exit gate: Public Demo #1 + ablation tables + ≥90% defect recall & low false alarms/100 assets.* |
| **Phase 3: Embodied Inspection (Site-to-Sim)** *(Swap with Phase 4 at Wk 13 if targeting AI/Post-Training job switch immediately!)* | **Weeks 13–17** | `sim_robotics`: export `core_bim` mechanical room into single high-quality **MuJoCo** scene + **ROS 2** + mobile rover + RRT/A\* waypoint planner + virtual LiDAR streaming live into `lidar_3d` → `audit_engine` Mode C → Three.js viewer, followed by same pipeline on a **recorded real sensor dataset** (true sim-to-real proof). *Exit gate: 60-sec closed-loop video.* |
| **Phase 4: Agentic RL & Post-Training Research** | **Weeks 18–21** | `agents_rl` `OpenEnv` (`TakeoffEnv` + `AuditEnv`) + strict progression: Deterministic baseline → Frontier model w/ tools → Open-weight w/ tools → SFT (`SFTTrainer` + SARM filtering) → Distillation (`DistillationTrainer`) → Gated GRPO (`GRPOTrainer` against **independent ground truth**, zero circularity). *Exit gate: Published 5-way benchmark table on defect F1, BOQ MAPE, latency & cost.* |
| **Phase 5: Real Validation & Market Launch** | **Weeks 22–26** | Evaluate on 5–10 independent real projects, record real Autodesk Revit import compatibility separately, package reproducible Docker/`uv` setup + live demo + technical write-up + EPC pilot & hiring launch. |

---

## 7. Benchmark Tiers & Evaluation Metrics (Zero Sloppy Work)

* **5-Tier Dataset Pyramid (Always split by layout family & project template — never by random tiles!):**
  1. `10` hand-calculated scenes (mathematical correctness)
  2. `50` difficult scenes (edge cases & failure analysis)
  3. `500` procedural scenes (CI regression testing)
  4. `5,000+` procedural scenes (training & large-scale evaluation)
  5. `5–10` independent real projects (commercial validation)
* **Mandatory Evaluation Metrics:** Defect precision & recall by category, **false alarms per 100 assets**, BOQ quantity MAPE, registration error & P95 spatial deviation (mm), `%` of inspections routed to human review, time saved per project, cost per verified asset, PyTorch↔ONNX numerical parity, and zero-shot performance on unseen drawing conventions.
