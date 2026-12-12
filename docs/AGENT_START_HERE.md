# Agent Start Here — Operating Contract for `plan2boq-spatial-ai`

**Read first:** [ROADMAP_AND_ARCHITECTURE.md](ROADMAP_AND_ARCHITECTURE.md) and [SITEMASTER_REUSE_MANIFEST.md](SITEMASTER_REUSE_MANIFEST.md).

---

## Strict Starting Order (Do NOT Skip Phase 0)

Start strictly with **Phase 0 (`Weeks 1–3`)** before writing any ML training code, VLM prompts, or MuJoCo/ROS 2 simulator code:

1. **Monorepo Bootstrap:** Finalize `uv` workspace (`pyproject.toml` + `packages/*`), `ruff`, `pytest`, and clean editable installs across packages.
2. **`packages/core_bim/` (The Contract):**
   * Implement strict Pydantic v2 `SpatialGraph` (3D SE(3) poses, bounding boxes, topology edges, `Measured | Derived | Assumed` provenance, `confidence`, `tolerance_mm`, `sheet_ref`/`point_cloud_bbox`, and Archetype A Data Center / Substation / Industrial MEP node types).
   * Implement `IfcOpenShell` IFC4 exporter (validates cleanly & tessellates to meshes for Three.js / MuJoCo).
   * Port pure-Python `estimating/engine/` + `excel.py` from `SiteMaster-Backend` and extend for Priced BOM + Schedules.
3. **`packages/synthetic_gen/` (The Data Factory):**
   * Build procedural Archetype A facility generator (Data Center hall, Substation/BESS yard, Industrial MEP room) emitting paired: ground-truth `SpatialGraph` + IFC4 + 2D CAD/PDF + noisy raycasted `Open3D` LiDAR point cloud + ground-truth BOQ/BOM + **injected physical/cross-sheet/code/LiDAR defects**.
4. **`packages/audit_engine/` (The Deterministic Oracle):**
   * Implement Modes A (Code/Clearances/Clashes), B (Cross-Sheet & BOQ Consistency), C (Design vs. As-Built LiDAR Diff & % Complete), and D (Temporal T1 vs. T2 Drift) with machine-readable `AuditReport`.
   * Write `pytest` CI proving **100% deterministic catch rate** on synthetic injected defects before Phase 1 begins.

---

## Non-Negotiable Guardrails

* **Hardware:** Local GPU is **RTX 4060 Ti (8 GB VRAM)** (`uv`, `pytest`, `core_bim`, `audit_engine`, `SegFormer` ONNX INT8, `Open3D`/RANSAC, `MuJoCo`/`mjlab` capped at `--env.scene.num-envs 1024–2048`, `VGGT`/`LingBot-Map` windowed 8–16 keyframes BF16/FP16, 4B/4-bit VLM verifier). Heavy training (`Qwen2.5-VL` QLoRA, `PointTransformerV3`, `RT-DETR`, `GRPO RL`) runs on rented 24 GB cloud GPUs (RunPod/Vast.ai) or free Kaggle `2× T4`.
* **Scope Cuts (Reject Strictly Before Mid-2027):** NO humanoid locomotion (Unitree G1/SONIC/AMP/HUSKY/SuperMimic), NO pixel-prediction video world models (DreamZero/Cosmos/EgoWM), NO teleop/manipulation VLAs or physical arms (SmolVLA tabletop/EgoScale/SO-100/HIL-SERL).
* **Licenses:** Permissive/commercial-safe only (MIT, Apache-2.0, BSD, LGPL). Never add PyMuPDF (AGPL), Ultralytics (AGPL), or LibreDWG (GPL).
* **Quality Bar:** Zero notebook spaghetti, building-level leak-free splits, controlled ablation tables, PyTorch↔ONNX parity tests, and honest failure analysis in every module README.
