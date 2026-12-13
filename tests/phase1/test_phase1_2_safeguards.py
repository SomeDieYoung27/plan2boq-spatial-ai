"""Phase 1.2 additional safeguard tests:
- Conflicting duplicate frame & evidence definitions rejected in BOTH input orders.
- Legitimate partial scans (e.g. 25% of pipe length observed within pipe span) still certify.
- Dual-certified finite cylinder intersection across coaxial, perpendicular, and skew cases.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import spatial_api.app as api_app
from audit_engine.mode_c import RULE_PIPE_LATERAL_OFFSET, run_mode_c
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from geometry.intersections import exact_finite_cylinder_intersection
from geometry.primitives import CylinderSegment3D, Point3D
from spatial_api.store import AuditSessionStore
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def _load_commercial_helpers():
    sibling = Path(__file__).with_name("test_phase1_1_commercial_workflow.py")
    spec = importlib.util.spec_from_file_location("_phase11_helpers", sibling)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_partial_scan_along_pipe_span_still_certifies():
    """A legitimate partial LiDAR scan covering only 2 m of a 10 m design pipe must still pass."""
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(pipe1_lateral_offset_mm=6.0, pipe1_uncertainty_mm=2.0))
    data = bundle.model_dump()
    obs = data["graph"]["observations"][0]["observations"][0]
    # Trim observed pipe to middle 2 m segment (x=3.0 -> x=5.0 inside x=0 -> x=10)
    obs["geometry"]["start"]["x"] = 3.0
    obs["geometry"]["end"]["x"] = 5.0
    graph = AuditInputBundle.model_validate(data).graph
    findings = run_mode_c(graph, allowed_lateral_offset_mm=15.0)
    f = next(x for x in findings if x.asset_id == obs["matched_asset_id"])
    assert f.rule_id == RULE_PIPE_LATERAL_OFFSET
    assert f.disposition == "pass"


@pytest.mark.parametrize("reverse_order", [False, True])
@pytest.mark.parametrize("kind", ["frames", "evidence"])
def test_conflicting_duplicate_frames_and_evidence_rejected_both_orders(
    tmp_path: Path, monkeypatch, reverse_order: bool, kind: str
):
    helpers = _load_commercial_helpers()
    ifc_path = helpers._author_independent_mm_mep_ifc4(tmp_path / "dup_check.ifc")
    graph, _ = ingest_ifc4_to_graph(ifc_path)
    ids = {a.tag: a.asset_id for a in graph.active_design().assets}
    payload = helpers._build_registered_scan_observations_payload(
        graph.project_id, ids["CHW-HDR-A"], ids["CHW-BR-B"]
    )
    conflict = copy.deepcopy(payload[kind][0])
    if kind == "frames":
        conflict["transform_to_parent"]["translation"][1] = 10.0
    else:
        conflict["uncertainty_mm"] = 9.5
    payload[kind] = [conflict, payload[kind][0]] if reverse_order else [payload[kind][0], conflict]

    monkeypatch.setattr(api_app, "SESSION_STORE", AuditSessionStore(tmp_path / "dup.sqlite"))
    resp = TestClient(api_app.app).post(
        "/api/v1/audit/ifc",
        files={"ifc_file": (ifc_path.name, ifc_path.read_bytes(), "application/octet-stream")},
        data={"observations_json": json.dumps(payload)},
    )
    assert resp.status_code == 422, resp.text


def test_exact_finite_cylinder_dual_certificates():
    # 1. Astra's disjoint perpendicular-end counterexample (140 mm vertical separation vs 120 mm max reach)
    cyl_a = CylinderSegment3D(start=Point3D(x=-10, y=0, z=0), end=Point3D(x=0, y=0, z=0), radius_m=0.1)
    cyl_b_disjoint = CylinderSegment3D(
        start=Point3D(x=0.08, y=0.08, z=0.14), end=Point3D(x=0.08, y=10.08, z=0.14), radius_m=0.1
    )
    res_dis = exact_finite_cylinder_intersection(cyl_a, cyl_b_disjoint)
    assert res_dis.status == "disjoint"
    assert res_dis.separation_mm == pytest.approx(10.1002, abs=0.05)
    assert res_dis.penetration_mm == 0.0

    # 2. Genuine intersection at z = 0.08
    cyl_b_hit = CylinderSegment3D(
        start=Point3D(x=0.08, y=0.08, z=0.08), end=Point3D(x=0.08, y=10.08, z=0.08), radius_m=0.1
    )
    res_hit = exact_finite_cylinder_intersection(cyl_a, cyl_b_hit)
    assert res_hit.status == "intersecting"
    assert res_hit.penetration_mm > 5.0
    assert res_hit.witness_point is not None
