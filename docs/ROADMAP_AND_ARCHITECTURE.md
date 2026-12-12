# Upgraded Master Architecture, End-to-End Roadmap & Execution Context

> **Read this entire document before writing a single line of code.**
> It captures every strategic decision, module specification, hardware guardrail, scope cut, ML engineering standard, and phase exit gate for `plan2boq-spatial-ai`.

---

## 1. Strategic Target & Dual Leverage

* **Target Asset Class (Archetype A — Fixed Physical Assets):**
  * **Data Centers** (switchgear rooms, UPS/BESS, chillers/AHUs/CRACs, raised-floor MEP, cable trays, fire/piping)
  * **Grid Substations / BESS** (transformers, switchgear clearances/setbacks, busbars, conduits, earthing/trenches)
  * **Renewable & Industrial EPCs** (process skids, pipe racks, valves, structural steel, civil foundations)
* **Lifecycle Flows Covered (Flows 2–4):**
  * **Flow 2 — Detailed Engineering & BOQ:** Drawing vs. Code compliance, Cross-Sheet consistency, BOQ / Priced BOM / Schedules / IFC4 generation.
  * **Flow 3 — Construction As-Built QA:** Design Graph vs. As-Built LiDAR / RGB Video-to-3D tolerance drift (mm/cm) + percentage-complete billing certification.
  * **Flow 4 — Autonomous O&M Inspection:** Temporal `T1 vs. T2` asset drift/damage detection + closed-loop Site-to-Sim autonomous inspection rover/quadruped/drone.
* **Dual Leverage:**
  1. **Commercial / Company Wedge:** Global-grade spatial engineering & B2B physical audit software targeting US / UAE / EU + Tier-1 Indian megaprojects.
  2. **Career / Hiring Leverage:** Deep, verifiable **Post-Training RL (GRPO/OpenEnv) + Spatial Computer Vision + 3D LiDAR + Robotics Sim-to-Real** portfolio targeting Applied AI, Post-Training, Spatial AI, and Robotics Perception roles by mid-2027 (with early job-switch public proof milestones starting Week 8–10 and Week 15–16).

---

## 2. Competitive & Research Benchmarks (What We Synthesize)

| Benchmark / Reference | Core Capability We Incorporate | Where It Lives |
|---|---|---|
| **Fable 5.2 / Claude (PDF → 3D IFC)** | Multi-sheet PDF floor plans + elevations/sections → walls, openings, levels, roof forms → IFC4 with explicit **measured vs. inferred/assumed** provenance flags. | `vision_2d/` + `core_bim/` |
| **The Takeoff AI (193-sheet HVAC/WTP Bid Set → Priced BOM + 3D)** | Multi-sheet industrial bid ingestion, symbol/length/material counts, cross-sheet referencing, priced BOM + BOQ + 3D model, explicit time-saved reporting. | `vision_2d/` + `core_bim/` + `audit_engine/` (Mode B) |
| **Moving Atoms (188M-pt Plant Scan → Native BIM + One-Click Docs)** | LiDAR scan → native building + pipes/fittings/valves/equipment/steel → one-click **"Generate Documents"** (MTO, schedules, equipment/valve/steel/switchgear registers, annotated 2D DXF/PDF). | `lidar_3d/` + `core_bim/docgen/` |
| **Mach9 (LiDAR/Drawing Feature Extraction + Active Learning)** | AI suggests, human edits, system logs corrections and learns via uncertainty/disagreement sampling. | `vision_2d/` active loop + `apps/web/` |
| **Hugging Face "Post-Training Agents" (`train-agents`, `TRL`)** | Full 5-step post-training curriculum: **1. SFT on multi-turn tool traces** (`SFTTrainer`, completion-only loss) → **2. Distillation** (`DistillationTrainer`) → **3. GRPO RL** (`GRPOTrainer`, deterministic verifiable rewards) → **4. Interactive RL in `OpenEnv`** → **5. Harnesses & Scale** (`AsyncGRPOTrainer` + reproducible evals). | `agents_rl/` |

**Core Architectural Principle (Why We Never Build a Black Box):**
> Neither Mach9 nor The Takeoff AI uses an end-to-end "PDF → BOQ" or "LiDAR → Revit" black-box neural net. Every real system pairs **Targeted ML Perception** (2D/3D segmentation, symbol detection, VLM schedules) with **Deterministic Geometric Solvers & Code Rules** (vector snapping, RANSAC plane/cylinder fitting, 3D clearance/clash kernels, IS 1200 math) anchored on **one typed, auditable `SpatialGraph`**.

---

## 3. Master Architecture Diagram

```text
[2D Plans / HVAC / P&ID / Electrical SLDs]    [3D LiDAR (.ply/.las/.e57) + Site RGB Video]
                     │                                              │
                     ▼                                              ▼
      MODULE 2: vision_2d/                           MODULE 3: lidar_3d/ (Perception + 3D)
      • SegFormer-B2 (Dice+Focal, ONNX INT8)         • Feed-Forward/Streaming 3D: VGGT / LingBot-Map
      • RT-DETR (FloorPlanCAD + PID2Graph + SLD)       (RGB walk-through video → 3D mesh/pose, windowed)
      • Qwen2.5-VL QLoRA (Schedules, Specs, Legends) • Open3D voxelization, ICP/FGR registration, slicing
      • Active Learning uncertainty loop (Mach9)     • PointTransformerV3 / Sonata (3D semantic seg)
                     │                               • RANSAC planes (walls/slabs) & cylinders (pipes/conduits)
                     │                               • Temporal T1-vs-T2 & Scan-vs-Plan geometry extraction
                     │                                              │
                     └──────────────► MODULE 4: core_bim/ ◄─────────┘
                                      Shared Typed Building/Plant Graph (Pydantic v2)
                                      Node Provenance: [Measured | Derived | Assumed]
                                      • IFC4 Export (IfcOpenShell, Revit/BlenderBIM) + Three.js 3D Viewer
                                      • One-Click "Generate Documents" (Moving Atoms):
                                        IS 1200 BOQ + Priced BOM + Door/Struct/Equipment/
                                        Valve/Pipe/Steel/Switchgear Schedules + 2D DXF/PDF
                                                    │
                        ┌───────────────────────────┴───────────────────────────┐
                        ▼                                                       ▼
    MODULE 5: audit_engine/ (Physical Error & Compliance)      MODULE 6: sim_robotics/ (Site-to-Sim Loop)
    Deterministic Geometry + Code Rules (Zero Hallucination)   • Export core_bim / LingBot-Map mesh → MuJoCo/mjlab
    • Mode A (Flow 2): Drawing vs. Code (clearances/setbacks)  • ROS 2 bridge + SE(3) frames + RRT/A* waypoint planner
    • Mode B (Flow 2): Cross-Sheet & Drawing-vs-BOQ conflicts  • Simulated mobile rover/quadruped/drone w/ virtual LiDAR
    • Mode C (Flow 3): Design Graph vs. As-Built LiDAR diff    • Closed-loop: Robot scans sim site → feeds lidar_3d/
      (millimeter/cm tolerance drift + billing certification)    → triggers live audit_engine/ deviation flags
    • Mode D (Flow 4): Temporal T1 vs. T2 asset drift/damage
                        │                                                       │
                        └───────────────────────────┬───────────────────────────┘
                                                    ▼
                    MODULE 1: agents_rl/ (HF Post-Training Agents — All 5 Steps)
                    • Custom OpenEnv (TakeoffEnv + AuditEnv) + 5,000+ synthetic projects
                      (injected cross-sheet, clearance, BOQ, & as-built LiDAR defects)
                    • Step 1: SFT on multi-turn tool traces (SFTTrainer) + SARM-style trajectory filtering
                    • Step 2: Teacher → Student Distillation (DistillationTrainer)
                    • Step 3–4: GRPO RL w/ deterministic 0/1 engineering & geometry rewards (SimpleVLA-RL pattern)
                      + optional lightweight VLM progress/audit verifier (RoboReward 4B / 4-bit 8B)
                    • Step 5: Reproducible Eval Harness (accuracy, recall on injected flaws, cost vs. Frontier APIs)
```

---

## 4. Module-by-Module Technical Specification

### 4.1 `packages/core_bim/` — Shared Spatial Graph, IFC4 Export & Document Engine *(Build Contract First)*
* **Data Model (`SpatialGraph`, Pydantic v2):**
  * Strict typed node-edge 3D spatial graph representing: `wall`, `slab`, `column`, `beam`, `footing`, `stair`, `door`, `window`, `room`, `hvac_duct`, `pipe`, `valve`, `switchgear`, `transformer`, `bess_rack`, `cable_tray`, `equipment`, `clearance_zone`.
  * SI units everywhere (m, m², m³, mm for tolerances). Full 3D SE(3) poses + oriented/axis-aligned bounding boxes + explicit topology edges (`hosts`, `connects_to`, `bounded_by`, `requires_clearance`, `supersedes`).
* **Provenance Tracking:** Every numeric attribute / node carries:
  * `source_type ∈ {"Measured", "Derived", "Assumed"}`
  * `confidence ∈ [0.0, 1.0]`
  * `tolerance_mm: float | None`
  * `sheet_ref` (2D source PDF/DXF bbox/layer/guid) and/or `point_cloud_bbox` (3D source scan bounds).
* **Interoperability & UI:**
  * `IfcOpenShell` (`ifcopenshell.api`) exporter generating valid **IFC4** (verified in Autodesk Revit & BlenderBIM) + clean triangle mesh export for MuJoCo/mjlab and Three.js.
  * Lightweight **Three.js** web viewer (`apps/web/`) overlaying 2D plans, 3D point clouds, clash heatmaps, trust colors (`Measured | Derived | Assumed`), and deviation bounding boxes.
* **Document Generation ("Moving Atoms"):**
  * Deterministic one-click pipeline outputting:
    * **IS 1200 BOQ** (Abstract + auditable `Nos × L × B × D` Measurement Sheet + `"Less:"` deductions + Review Flags in Excel)
    * **Priced BOM / Material Take-Off** (cement, sand, aggregate, bricks/blocks, steel kg, pipe by DN/NPS size, valves, fittings, cable, switchgear/equipment rolled up & priced)
    * **Schedules / Registers:** Door/Window, Structural (Column/Beam/Footing/Slab/Steel), Equipment, Valve, Pipe, Switchgear Schedules
    * **Annotated 2D DXF / PDF redlines** (`ezdxf` / `reportlab`).

### 4.2 `packages/synthetic_gen/` — Procedural Multi-Modal Dataset & Defect Generator *(Phase 0 Core)*
* **Output:** Procedurally generates **500 → 5,000+ unique, leak-free synthetic Archetype A projects** (Data Centers, Grid Substations/BESS, Industrial MEP/Building rooms), each containing:
  1. Ground-truth `SpatialGraph` JSON + IFC4 model
  2. Paired 2D vector CAD (DXF/PDF) + realistically degraded scanned sheets (DPI 150–300, skew ±3°, noise, grey paper)
  3. Simulated noisy/occluded 3D LiDAR point clouds (raycasted via `Open3D`)
  4. Ground-truth IS 1200 BOQ, Priced BOM, Schedules & DSR/Company Rate Library
  5. **Deliberately injected ground-truth physical, code, cross-sheet, BOQ, and as-built LiDAR defects** (exact IDs, coordinates, rule IDs, cost impact) — powering both automated `audit_engine` regression tests AND the deterministic 0/1 reward oracle for `agents_rl`.

### 4.3 `packages/vision_2d/` — 2D Engineering Drawing & Schematic Extraction
* **Deterministic CAD I/O Layer (Cherry-Picked Utilities):** `pypdfium2` fast loader, `ezdxf` + MIT `dwg2dxf` (ACadSharp) + ODA fallback, `RapidOCR` for outlined text, metric + feet-inch unit parser, dimension-voting scale calibration, and least-squares 2D similarity sheet alignment (`fit.py`).
* **Semantic Segmentation:** `SegFormer-B2` trained with **Dice + Focal Loss** (solving thin-wall class imbalance) on building-level leak-free splits of `CubiCasa5k` + `FloorPlanCAD` + `synthetic_gen` degraded scans. Sliding-window tiled inference + **vector snapping** (ML classification + exact CAD coordinate precision) + **ONNX Runtime FP16/INT8 export** with numerical parity tests.
* **Object & Symbol Detection:** `RT-DETR` / `RF-DETR` (Apache-2.0 — **no Ultralytics AGPL!**) fine-tuned on `FloorPlanCAD` + `PID2Graph` + synthetic Electrical SLD / Data Center MEP symbols (valves, pumps, breakers, transformers, air handlers, diffusers, doors, columns). Report mAP@50, mAP@50:95, confusion matrix, and failure analysis.
* **Tables, Schedules & Legends:** `Qwen2.5-VL` with **QLoRA** extracting strict Pydantic JSON from title blocks, legends, equipment schedules, and callout notes, benchmarked head-to-head against base 7B and frontier APIs on accuracy, latency, and cost.
* **Active Learning Loop (Mach9 Pattern):** Entropy / model-disagreement uncertainty scorer routing low-confidence crops to a fast review queue; empirical **Uncertainty Sampling vs. Random Sampling** data-efficiency curve.

### 4.4 `packages/lidar_3d/` — 3D Point Cloud Processing & Video-to-3D Perception
* **Dual 3D Ingestion:**
  * **Raw LiDAR (`.ply`, `.las`, `.laz`, `.e57`):** `laspy` (BSD) + `pye57` (MIT) + `Open3D` (MIT) — voxel downsampling, statistical outlier removal (SOR), elevation-histogram storey slicing, global **FGR (Fast Global Registration)** + local **ICP** registration into `core_bim` world coordinates.
  * **Monocular Site Video (Phase 1 / Robotics Upgrade):** `VGGT` / `LingBot-Map` in **windowed / keyframe mode** (8–16 frames BF16/FP16 on local 8 GB VRAM; longer sequences on 24 GB cloud) turning ordinary site walk-through RGB video into metric-scaled 3D point clouds, meshes, and camera trajectories with classical SLAM drift/loop-closure sanity checks.
* **3D Segmentation & Deterministic Primitive Fitting:**
  * Pretrained / fine-tuned **PointTransformerV3 / Sonata** (MIT/Apache-2.0) on `S3DIS` + raycasted `synthetic_gen` industrial plant scans for semantic 3D labeling (`wall`, `floor`, `ceiling`, `column`, `beam`, `pipe`, `valve`, `duct`, `switchgear`, `clutter`).
  * Deterministic `Open3D` **RANSAC plane fitting** (walls, floors, ceilings) and **RANSAC cylinder fitting** (pipes, conduits, round columns → exact centerline, OD snapped to standard DN/NPS nominal sizes, exact length).
  * Controlled benchmark: `RANSAC-only` baseline vs. `PTv3 + RANSAC` (point mIoU + cm dimensional error).
* **Scan-vs-Plan & Temporal Geometry Extraction:** Computes signed point-to-mesh / primitive-to-graph deltas (`Δx, Δy, Δz`, missing elements, unscheduled additions, `T1 vs. T2` displacement) and emits structured delta records into `audit_engine/`.

### 4.5 `packages/audit_engine/` — Deterministic Physical Error & Compliance Engine
* **Rule Engine (Pure Python + 3D Geometry Kernels, Zero LLM Guessing):**
  * **Mode A — Drawing vs. Code (Flow 2):** Checks MEP clearances, switchgear/transformer working setbacks (e.g., NEC / IEC / IS electrical working clearance zones), egress corridor widths, structural spans, and 3D hard/soft clash intersections directly on `SpatialGraph`.
  * **Mode B — Cross-Sheet & BOQ Consistency (Flow 2):** Flags contradictions across architectural / structural / MEP / P&ID / SLD sheets (duplicate floors, mismatched levels, tag/size disagreements, plan-vs-section mismatches) and compares derived `SpatialGraph` quantities against contractor BOQ/BOM line items.
  * **Mode C — Design vs. As-Built LiDAR Diff (Flow 3):** Flags out-of-tolerance installations (e.g., pipe offset > 15 mm, wall shift > 20 mm, missing slab penetration, unbuilt/extra element) and computes **percentage-complete certification** for contractor progress billing.
  * **Mode D — Temporal Asset Integrity (Flow 4):** Compares `T1` vs. `T2` scans to flag structural drift, beam/pipe sag, corridor obstructions, or asset degradation over time.
* **Output Contract (`AuditReport`, Pydantic v2):** Machine-readable findings (`finding_id`, `mode`, `severity`, `rule_id`, `element_ids`, exact 3D coordinates/bbox, `delta_mm`, `estimated_rework_cost`, `evidence`) used simultaneously for **Three.js UI redlines**, **Excel/PDF reports**, and the **deterministic 0/1 ground-truth reward oracle** for `agents_rl/`.

### 4.6 `packages/agents_rl/` — Post-Training Agent Harness *(All 5 Hugging Face `TRL` Steps)*
* **Custom `OpenEnv` (`TakeoffEnv` + `AuditEnv`):** Multi-turn stateful tool-calling environment over `synthetic_gen` projects (5,000+ scenes). Tools include `list_sheets`, `calibrate_scale`, `query_spatial_graph`, `run_vision_crop`, `run_lidar_diff`, `run_audit_mode`, `reject_duplicate_sheet`, `compute_boq`, `search_rates`, `submit_report`.
  * *Important RL Design Rule:* Keep multi-turn GRPO rollouts **structured-tool/text-first** (not raw 4000×4000 image pixels per turn) so 8-rollout × 6-turn GRPO runs fast and fits cleanly on 24 GB cloud GPUs.
* **5-Step Post-Training Pipeline (HF `TRL`):**
  1. **Step 1 — SFT (`SFTTrainer`):** Supervised fine-tuning of a compact open-weight model (`Qwen3-4B` / `Qwen2.5-3B` / `Qwen2.5-7B`) on verified multi-turn teacher tool traces with **completion-only loss masking** + **SARM-style trajectory/step quality filtering**.
  2. **Step 2 — Distillation (`DistillationTrainer`):** Distill frontier/large teacher traces & distributions into a fast, cheap open-weight student model.
  3. **Steps 3–4 — GRPO RL in `OpenEnv` (`GRPOTrainer`):** Group Relative Policy Optimization using **deterministic 0/1 engineering & geometry rewards from `audit_engine/`** (`SimpleVLA-RL` pattern: schema validity, injected defect precision/recall, BOQ MAPE within tolerance, zero hallucinated rule citations) + optional quantized **RoboReward-style lightweight VLM verifier** (`4B` or `4-bit 8B`) for visual disambiguation. Track reward curves, KL divergence, and completion length in W&B (watch for reward hacking!).
  4. **Step 5 — Reproducible Eval Harness (`AsyncGRPOTrainer` + Fixed Held-Out Benchmark):** Compare `Base Student` vs. `SFT` vs. `Distilled` vs. `SFT + GRPO` vs. `Frontier APIs (Gemini/Claude/GPT)` on **defect F1**, **BOQ MAPE**, **tool-error rate**, **avg turns**, **latency**, and **cost per project**.

### 4.7 `packages/sim_robotics/` — Site-to-Sim Autonomous Inspection Bridge
* **Scene Pipeline:** Exports reconstructed `core_bim` IFC4 meshes and `LingBot-Map` facility meshes cleanly into **MuJoCo / `mjlab`** (optional Isaac Sim USD export).
* **Classical Navigation Slice (NO Bipedal Gait Training):** Uses off-the-shelf wheeled rover / quadruped / drone kinematics, SE(3) coordinate transforms, **ROS 2** pub/sub topics, and **RRT / A\*** waypoint path planning covering all inspection targets from `SpatialGraph`.
* **Closed-Loop Virtual Inspection:** Simulated robot navigates the facility carrying a virtual LiDAR/depth sensor → streams point clouds over ROS 2 → triggers `lidar_3d/` registration → runs `audit_engine/` Mode C live → highlights detected as-built deviations in the **Three.js** viewer.

---

## 5. Explicit Scope Cuts *(Strict Rejections Before Mid-2027)*

Reject these distractions ruthlessly so the monorepo ships cleanly and on schedule:
1. **NO humanoid locomotion / whole-body control** (`Unitree G1`, `SONIC`, `AMP`, `HUSKY`, `SuperMimic`). Industrial inspection uses wheeled rovers, drones, or quadrupeds with off-the-shelf locomotion controllers.
2. **NO pixel-prediction video world models** (`DreamZero`, `Cosmos Policy`, `EgoWM`) — hyperscaler compute burn with zero ROI for metric engineering inspection.
3. **NO human teleop / manipulation VLAs or physical robot arms** (`SmolVLA` tabletop tasks, `EgoScale`, `SO-100/101`, `HIL-SERL`). Keep VLAs (`π0.5`, `MolmoAct 2`, `InternVLA-M1`) as read-only conceptual literacy only.
4. **NO AGPL / GPL dependencies in core code:** No `PyMuPDF` (AGPL), no `Ultralytics` (AGPL), no `LibreDWG` (GPL). Use permissive commercial-safe licenses only (`pypdfium2`, `ezdxf`, `ACadSharp`, `IfcOpenShell` LGPL, `Open3D` MIT, `laspy` BSD, `pye57` MIT, `SegFormer`/`RT-DETR`/`RF-DETR`/`Qwen2.5-VL`/`TRL` Apache-2.0, `PointTransformerV3`/`Sonata` MIT/Apache-2.0).

---

## 6. Hardware Guardrails & Lean Compute Split

| Environment | Hardware | Assigned Workloads | Strict Constraints / Config |
|---|---|---|---|
| **Local Dev & Debug (₹0/hr)** | **RTX 4060 Ti (8 GB VRAM)** | Monorepo dev, `core_bim`, `synthetic_gen`, `audit_engine`, `SegFormer` ONNX INT8, `Open3D`/RANSAC, `LingBot-Map`/`VGGT` short clips, `MuJoCo`/`mjlab` + ROS 2, `TakeoffEnv`/`AuditEnv` smoke tests, `pytest`/Playwright CI. | `uv` + PyTorch + W&B; `mjlab` capped at `--env.scene.num-envs 1024–2048`; `VGGT`/`LingBot-Map` capped at **8–16 keyframes in BF16/FP16** locally; VLM verifier strictly **4-bit / 4B only**. |
| **Free Cloud Burst (₹0)** | **Kaggle `2× T4` (32 GB, 30 hrs/wk)** + **HF Spaces** + **W&B Free** | Prototyping, mid-size `SegFormer` / `SFTTrainer` runs, public interactive web demos, experiment tracking. | Always launch via thin 10-line launcher cloning the clean repo (`python scripts/train.py --config ...`). |
| **Rented Cloud GPU (~₹25–₹130/hr)** | **24 GB+ (RTX 4090 / L4 / A10G / A100)** via RunPod / Vast.ai | Full multi-hour runs: `Qwen2.5-VL` QLoRA, `PointTransformerV3`, `RT-DETR` full epochs, full SFT / Distillation / GRPO RL runs, long `LingBot-Map` clips. | Target lean R&D budget: **~₹3,000 – ₹6,000 total** across all full-epoch training bursts. |

---

## 7. End-to-End 26-Week Phase Plan & Exit Gates

> **Execution Guardrail (Vertical-Slice First):** Do NOT get trapped spending 12 weeks polishing 6 ML models in isolation before the pipeline connects end-to-end. Close a **thin, runnable vertical slice** early in Phase 1 (so you have public demos by Week 8–10 and Week 15–16 for early recruiting/pilot leverage), then deepen every model iteratively.

| Phase | Timeline | Concrete Deliverables | Exit Gate ("Done" Criteria) |
|---|---|---|---|
| **Phase 0: Contracts & Synthetic Core** | **Weeks 1–3** | `uv` workspace root (`pyproject.toml`), `core_bim` Pydantic v2 3D `SpatialGraph` + `IfcOpenShell` IFC4 export + ported pure-Python BOQ/Excel engine, `synthetic_gen` outputting 500 → 5,000 synthetic Data Center / Substation / MEP scenes with injected errors, `audit_engine` Modes A–D skeleton + unit tests, `pytest` schema & geometry CI. | `pytest` passes 100%; synthetic scenes export valid IFC4 (opens in BlenderBIM/Revit) and `audit_engine` catches 100% of deterministic synthetic test cases before touching any ML weights. |
| **Phase 1: Spatial Perception + Audit Core** | **Weeks 4–12** | **Slice 1A (Wks 4–7):** `vision_2d` (`SegFormer-B2` Dice+Focal ONNX INT8 + CAD I/O/scale/vector-snap) + `lidar_3d` (`Open3D` + RANSAC planes/cylinders) + `audit_engine` Modes A–D + `apps/api` + `apps/web` Three.js viewer + One-Click BOQ/BOM/Schedule/DXF export. *(Early Public Demo #1 at Week 8–9!)*<br>**Slice 1B (Wks 8–12):** `RT-DETR` (`FloorPlanCAD` + `PID2Graph` + SLD), `Qwen2.5-VL` QLoRA schedules, `PointTransformerV3`/`Sonata`, `VGGT`/`LingBot-Map` video-to-3D, Mach9 active-learning curve. | Demo catches **90%+** of injected cross-sheet, clearance, & LiDAR deviations automatically; full ablation tables + ONNX parity tests + failure analysis published. |
| **Phase 2: Verifiable Agentic RL** | **Weeks 13–16** | `agents_rl` custom `OpenEnv` (`TakeoffEnv` + `AuditEnv`) + all 5 HF `TRL` post-training steps (`SFTTrainer` + SARM filtering → `DistillationTrainer` → `GRPOTrainer` with 0/1 `audit_engine` rewards + optional 4B/4-bit VLM verifier → `AsyncGRPO` / Eval Harness). *(Public Demo #2 at Week 16!)* | Published 5-way benchmark table (`Base` vs. `SFT` vs. `Distill` vs. `SFT+GRPO` vs. `Frontier APIs`) on defect F1, BOQ MAPE, latency, and cost + HF Dataset, Weights, & W&B curves. |
| **Phase 3: Site-to-Sim Robotics Loop** | **Weeks 17–22** | `sim_robotics` exporting `core_bim` / `LingBot-Map` facility mesh into `MuJoCo`/`mjlab` + ROS 2 bridge, SE(3) transforms, RRT/A\* waypoint planner navigating a virtual LiDAR rover/drone, streaming scans live into `lidar_3d` + `audit_engine` Mode C. | Recorded **60-second closed-loop video**: *Design Plan → Simulated Robot Scans Site over ROS 2 → Live As-Built Deviation Flagged in Three.js viewer.* |
| **Phase 4: Packaging & Market Launch** | **Weeks 23–26** | Clean public README, architecture diagrams, reproducible Docker/`uv` setup, live interactive HF Space / web demo, benchmark write-up targeting Applied AI / Spatial / Robotics Perception founders & US/UAE/EU/India EPC pilot outreach. | 1-command reproducible setup, live clickable demo, full public benchmark write-up & outreach campaign live. |

---

## 8. Non-Negotiable ML Engineering Standards (Zero Sloppy Work)

1. **Zero Notebook Spaghetti:** All code lives in typed `packages/*` with YAML configs, CLI entrypoints (`scripts/train.py`, `scripts/eval.py`, `scripts/export_onnx.py`), and `pytest` unit tests. Notebooks are thin 10-line GPU launchers only.
2. **Zero Data Leakage:** Split strictly by **building / project / facility**, never across overlapping 2D tiles or 3D chunks. Commit hashed split manifests.
3. **Controlled Baselines & Ablations:** Never report a single magic number. Every perception and RL module ships a controlled ablation table (e.g., `OpenCV` → `SegFormer CE` → `+ Dice+Focal` → `+ Scan Aug` → `ONNX INT8`; `RANSAC-only` → `PTv3+RANSAC`; `Base` → `SFT` → `Distill` → `SFT+GRPO` → `Frontier API`).
4. **Honest Error Analysis:** Every module README includes 3–5 concrete failure cases with visual/trace diagnosis and root cause.
5. **Reproducible Public Proof:** W&B training/reward curves, HuggingFace Model Cards & Datasets, numerical PyTorch↔ONNX parity tests, and live clickable demos.
