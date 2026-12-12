# `plan2boq-spatial-ai` — Spatial Verification Infrastructure for the Built World

> **We compare engineering designs, contractor quantities, and installed physical assets to find costly discrepancies before handover.**

**Strategic Target:** Archetype A Fixed Physical Assets (**Data Centers, Grid Substations / BESS, Renewable & Industrial EPCs**) across Lifecycle Flows 2–4 (**Detailed Engineering & BOQ → Construction As-Built QA → Autonomous O&M Inspection**).
**Wedge #1 (Phase 0–2):** Data center mechanical rooms & chilled-water piping (straight runs, elbows, valves, pumps, equipment envelopes, slab/wall penetrations, pipe schedules, and installation deviations).

---

## Core Architectural Principle: Separate Design, Physical Reality & Evidence

```text
                       Evidence Store (PDF / CAD / IFC / LiDAR / RGB)
                                             │
                           ┌─────────────────┴─────────────────┐
                           ▼                                   ▼
                     DesignGraph                       ObservationGraph
                  (What should exist)               (What was observed at T)
                           │                                   │
                           └─────────────────┬─────────────────┘
                                             ▼
                                      Reconciliation
                                 (geometry/ + uncertainty)
                                             ▼
                                   Asset Identity Graph
                                             │
                           ┌─────────────────┴─────────────────┐
                           ▼                                   ▼
                      AuditReport                         BOQ / BOM / Docs
                (Pass / Review / Fail)                (measurement/ + IFC4)
```

* **Zero silent conflation:** Engineering **tolerance** (`allowed_tolerance_mm`) is strictly separated from **measurement uncertainty** (`uncertainty_mm`), producing a 3-state metrology decision: **`Pass`**, **`Review / Inconclusive`**, or **`Fail`**.
* **Hybrid 2D Perception:** Exact **Vector / CAD** lines are preserved intact; **ML Perception** (`SegFormer-B2`, `RT-DETR`, `Qwen2.5-VL`) handles raster scans, semantic classification, ambiguity resolution, and schedules.

---

## Monorepo Layout & Dependency Direction

```text
plan2boq-spatial-ai/
├── pyproject.toml                   # uv workspace root
├── docs/
│   ├── ROADMAP_AND_ARCHITECTURE.md  # Full merged spec (3-graph model, 10 upgrades, Phases 0–5 to June 2027)
│   ├── SITEMASTER_REUSE_MANIFEST.md # Surgical cherry-pick manifest (pure-Python ported vs. reference vs. left behind)
│   └── AGENT_START_HERE.md          # Strict Phase 0 operating contract & 8 acceptance tests
├── packages/
│   ├── core_bim/                    # Strict 3D DesignGraph/ObservationGraph/Evidence contracts, units, IFC4, legacy adapter
│   ├── geometry/                    # First-class spatial math: SE(3)/Sim(3), 2D/3D registration, planes/cylinders, uncertainty
│   ├── measurement/                 # Pure-Python BOQ/BOM engine (IS 1200 + extensible standards, recipes, Decimal math)
│   ├── synthetic_gen/               # Procedural Data Center / Substation / MEP scenes + independent expected-defect manifests
│   ├── vision_2d/                   # Hybrid CAD/PDF I/O + SegFormer-B2 ONNX + RT-DETR + Qwen2.5-VL QLoRA + Mach9 active loop
│   ├── lidar_3d/                    # Open3D, FGR/ICP, PTv3/Sonata, RANSAC, VGGT/LingBot-Map (3 accuracy tiers)
│   ├── audit_engine/                # Deterministic Modes A/B/C/D rules + cost impact + non-circular RL reward oracle
│   ├── agents_rl/                   # OpenEnv (TakeoffEnv/AuditEnv), SFT, Distillation, GRPO, Eval Harness
│   └── sim_robotics/                # MuJoCo/mjlab, ROS 2 bridge, RRT/A* waypoint planner, virtual LiDAR closed loop
├── apps/
│   ├── api/                         # FastAPI orchestration + OpenAPI contracts
│   └── web/                         # React/TS + Three.js spatial evidence & deviation viewer
├── benchmarks/                      # Reproducible evaluation suites (geometry, takeoff, perception, audit, agents)
├── datasets/                        # Versioned dataset manifests, schemas & split hashes (zero leakage)
├── integrations/sitemaster/         # Optional future versioned import/export adapter
└── tests/                           # Deterministic schema, measurement, geometry, audit & E2E regression tests
```

Core packages (`core_bim`, `geometry`, `measurement`, `audit_engine`) stay strictly independent of Django, FastAPI, PyTorch, ROS 2, and external LLM providers.
