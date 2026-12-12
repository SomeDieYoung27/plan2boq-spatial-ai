"""Phase 0.1 hardening regression tests: rotated IFC frames, tamper detection, sensor tiers,
unprojected BOQ categories, manifest parity, and zero audit_engine -> synthetic_gen coupling."""
from __future__ import annotations

import ast
import math
from decimal import Decimal
from pathlib import Path

import ifcopenshell
import ifcopenshell.api
import numpy as np
import pytest

from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.mode_c import RULE_OBSERVABILITY_GATE
from audit_engine.runner import compare_report_to_manifest, run_audit
from core_bim.contracts import AuditInputBundle, SubmittedBoqLine
from core_bim.ifc_io import deterministic_ifc_guid, export_design_to_ifc4, round_trip_read_ifc4
from geometry.frames import CoordinateFrame, SE3
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def test_ifc_rotated_and_translated_frame_applies_to_boxes_and_pipes_and_catches_tampering(tmp_path: Path):
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    # Add a child frame translated (+5, +2, +1) and rotated +90 deg around Z
    tf = SE3.from_translation_yaw(5.0, 2.0, 1.0, math.pi / 2.0)
    frames = list(bundle.graph.frames.frames) + [
        CoordinateFrame(frame_id="rot-room", parent_frame_id="world", transform_to_parent=tf)
    ]
    design = bundle.graph.active_design()
    for a in design.assets:
        if a.asset_id in ("asset-pipe-chw-s-01", "asset-valve-chw-v-01"):
            a.coordinate_frame = "rot-room"
    graph = bundle.graph.model_copy(update={"frames": bundle.graph.frames.model_copy(update={"frames": frames})})

    ifc_path = export_design_to_ifc4(graph, tmp_path / "rotated.ifc")
    rt = round_trip_read_ifc4(ifc_path)
    assert rt.validation_errors == []
    by_id = {e.asset_id: e for e in rt.elements}

    # Pipe local start (1.0, 2.4, 2.8) rotated +90 deg -> (-2.4, 1.0, 2.8) + (5, 2, 1) = (2.6, 3.0, 3.8)
    pipe_rt = by_id["asset-pipe-chw-s-01"]
    assert pipe_rt.world_origin_m == pytest.approx((2.6, 3.0, 3.8), abs=1e-4)
    # Local pipe axis (+1, 0, 0) rotated +90 deg -> (0, +1, 0)
    assert pipe_rt.world_axis == pytest.approx((0.0, 1.0, 0.0), abs=1e-4)
    assert pipe_rt.length_m == pytest.approx(10.0, abs=1e-4)
    assert pipe_rt.diameter_mm == pytest.approx(200.0, abs=1e-3)

    # Valve local bottom center (3.0, 2.4, 2.8 - 0.225 = 2.575) -> (-2.4, 3.0, 2.575) + (5, 2, 1) = (2.6, 5.0, 3.575)
    valve_rt = by_id["asset-valve-chw-v-01"]
    assert valve_rt.world_origin_m == pytest.approx((2.6, 5.0, 3.575), abs=1e-4)
    assert valve_rt.box_dims_m == pytest.approx((0.35, 0.35, 0.45), abs=1e-4)

    # Tamper check: move the pipe solid +0.5 m in IFC without touching Pset_SpatialVerification
    model = ifcopenshell.open(str(ifc_path))
    elem = model.by_guid(deterministic_ifc_guid("asset-pipe-chw-s-01"))
    moved = np.eye(4, dtype=np.float64)
    moved[:3, 3] = [99.0, 99.0, 99.0]
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=moved)
    tampered = tmp_path / "tampered.ifc"
    model.write(str(tampered))

    rt_tampered = round_trip_read_ifc4(tampered)
    tampered_pipe = {e.asset_id: e for e in rt_tampered.elements}["asset-pipe-chw-s-01"]
    assert tampered_pipe.world_origin_m != pipe_rt.world_origin_m
    assert tampered_pipe.world_origin_m == pytest.approx((99.0, 99.0, 99.0), abs=1e-4)


def test_unprojected_boq_category_and_non_survey_sensor_tier_route_to_review():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    # Add an unprojected slab BOQ line -> must route to review, never compare against 0
    bundle.submitted_boq.lines.append(
        SubmittedBoqLine(
            line_id="boq-line-slab",
            asset_type="slab",
            description="Mechanical Room Concrete Slab",
            submitted_quantity=Decimal("28.8"),
            unit="m3",
        )
    )
    # Downgrade pipe 1 observation to visual RGB walkthrough -> cannot sign off mm tolerance
    bundle.graph.observations[0].observations[0].sensor_tier = "visual"

    report = run_audit(bundle)
    slab_f = [f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == "boq-line-slab"][0]
    assert slab_f.disposition == "review"

    p1_f = [f for f in report.by_rule(RULE_OBSERVABILITY_GATE) if f.asset_id == "asset-pipe-chw-s-01"][0]
    assert p1_f.disposition == "review"


def test_manifest_comparator_exact_match_across_mode_b_and_mode_c():
    cfg = MechanicalRoomConfig(
        seed=99,
        duplicate_pipe1_across_two_sheets=True,
        schedule_pipe1_diameter_mm=250.0,
        pipe1_lateral_offset_mm=24.0,
        pipe1_uncertainty_mm=3.0,
        pipe2_lateral_offset_mm=18.0,
        pipe2_uncertainty_mm=5.0,
    )
    bundle, manifest, _ = generate_mechanical_room(cfg)
    report = run_audit(bundle, allowed_lateral_offset_mm=cfg.allowed_lateral_offset_mm)
    diff = compare_report_to_manifest(report, manifest)
    assert diff == {"missing": [], "unexpected": []}


def test_audit_engine_core_has_zero_imports_from_synthetic_gen():
    pkg_dir = Path(__file__).resolve().parents[2] / "packages" / "audit_engine" / "src" / "audit_engine"
    for fname in ("models.py", "mode_b.py", "mode_c.py", "runner.py"):
        tree = ast.parse((pkg_dir / fname).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("synthetic_gen"), f"{fname} imports {node.module}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("synthetic_gen"), f"{fname} imports {alias.name}"
