# `plan2boq-spatial-ai` — Spatial AI, Physical Verification & Embodied Inspection Monorepo

**Strategic Target:** Archetype A Fixed Physical Assets (**Data Centers, Grid Substations / BESS, Renewable & Industrial EPCs**) across Lifecycle Flows 2–4 (**Detailed Engineering / BOQ → Construction As-Built QA → Autonomous O&M Inspection**).

**Dual Leverage:**
1. Global-grade spatial engineering & B2B physical audit software (US / UAE / EU + Tier-1 Indian megaprojects).
2. Staff-level **Applied AI / Post-Training RL / Spatial Perception / Robotics Sim-to-Real** portfolio & R&D platform by mid-2027.

---

## Master Architecture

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

## Monorepo Layout

```text
plan2boq-spatial-ai/
├── pyproject.toml                 # uv workspace root
├── docs/
│   ├── ROADMAP_AND_ARCHITECTURE.md # Full end-to-end spec, phases 0–4, guardrails, scope cuts & ML standards
│   ├── SITEMASTER_REUSE_MANIFEST.md# Surgical cherry-pick & reference manifest from prior drawings-to-BOQ work
│   └── AGENT_START_HERE.md        # Session handoff & strict execution rules (start strictly at Phase 0)
├── packages/
│   ├── core_bim/                  # SpatialGraph (Pydantic v2), IfcOpenShell IFC4 export, BOQ/BOM/DXF docgen
│   ├── synthetic_gen/             # Procedural CAD + IFC + noisy LiDAR + injected defect generator
│   ├── vision_2d/                 # SegFormer-B2 ONNX, RT-DETR, Qwen2.5-VL QLoRA, Mach9 active loop
│   ├── lidar_3d/                  # Open3D, PTv3/Sonata, RANSAC, VGGT/LingBot-Map video-to-3D
│   ├── audit_engine/              # Deterministic Modes A/B/C/D rules + cost impact + RL reward oracle
│   ├── agents_rl/                 # OpenEnv (TakeoffEnv/AuditEnv), SFT, Distill, GRPO, Eval Harness
│   └── sim_robotics/              # MuJoCo/mjlab scenes, ROS 2 bridge, RRT planner, virtual LiDAR loop
├── apps/
│   ├── api/                       # FastAPI backend orchestrating pipelines + OpenAPI contracts
│   └── web/                       # React/TS + Three.js 3D viewer (overlay plans, scans, audit flags)
└── tests/                         # Deterministic schema, geometry, & Playwright E2E regression tests
```

---

## Documentation Index

* **[docs/ROADMAP_AND_ARCHITECTURE.md](docs/ROADMAP_AND_ARCHITECTURE.md)** — Complete end-to-end technical architecture, module specs, hardware/budget split, 26-week phase plan with exit gates, scope cuts, ML quality bar, and licensing rules.
* **[docs/SITEMASTER_REUSE_MANIFEST.md](docs/SITEMASTER_REUSE_MANIFEST.md)** — Exact pure-Python utilities to cherry-pick (full IP owned), reference-only patterns, and real-world CAD edge cases from prior work.
* **[docs/AGENT_START_HERE.md](docs/AGENT_START_HERE.md)** — Strict operating contract for starting **Phase 0** cleanly before touching any ML weights or simulator code.
