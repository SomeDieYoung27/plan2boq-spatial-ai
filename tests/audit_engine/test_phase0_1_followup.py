"""Phase 0.1 follow-up regression cases covering the final 3 Astra findings:
1. Allocation-aware BOQ reconciliation using allocated_asset_ids (pass, fail, double-allocation, competing unallocated scopes)
2. Diameter unit normalization (200 mm vs 20 cm -> pass; 200 mm vs 200 cm -> fail)
3. Inactive scan evidence (quarantined and superseded LiDAR evidence -> review, never pass/fail)
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from audit_engine.mode_b import RULE_BOQ_RECON, RULE_SCHEDULE_DIAMETER
from audit_engine.mode_c import RULE_OBSERVABILITY_GATE
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle, SubmittedBoqLine
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room

PIPE_1 = "asset-pipe-chw-s-01"
PIPE_2 = "asset-pipe-chw-r-02"


def _allocated_two_scope_scene(supply_qty: float, return_qty: float) -> AuditInputBundle:
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_second_pipe=True))
    bundle.submitted_boq.lines = [
        SubmittedBoqLine(
            line_id="boq-supply",
            asset_type="pipe_run",
            description="CHW Supply Pipe DN200",
            submitted_quantity=Decimal(str(supply_qty)),
            unit="m",
            system="chw_supply",
            scope="supply",
            allocated_asset_ids=[PIPE_1],
        ),
        SubmittedBoqLine(
            line_id="boq-return",
            asset_type="pipe_run",
            description="CHW Return Pipe DN200",
            submitted_quantity=Decimal(str(return_qty)),
            unit="m",
            system="chw_return",
            scope="return",
            allocated_asset_ids=[PIPE_2],
        ),
    ]
    return AuditInputBundle.model_validate(bundle.model_dump())


def test_1_allocated_supply_and_return_10m_each_both_pass():
    report = run_audit(_allocated_two_scope_scene(10.0, 10.0))
    by_line = {f.asset_id: f for f in report.by_rule(RULE_BOQ_RECON)}
    assert by_line["boq-supply"].disposition == "pass"
    assert by_line["boq-supply"].expected_value == 10.0
    assert by_line["boq-return"].disposition == "pass"
    assert by_line["boq-return"].expected_value == 10.0


def test_2_allocated_supply_and_return_20m_each_both_fail():
    report = run_audit(_allocated_two_scope_scene(20.0, 20.0))
    by_line = {f.asset_id: f for f in report.by_rule(RULE_BOQ_RECON)}
    assert by_line["boq-supply"].disposition == "fail"
    assert by_line["boq-supply"].expected_value == 10.0
    assert by_line["boq-supply"].observed_value == 20.0
    assert by_line["boq-return"].disposition == "fail"
    assert by_line["boq-return"].expected_value == 10.0
    assert by_line["boq-return"].observed_value == 20.0


def test_3_double_allocated_asset_across_two_scopes_fails():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_second_pipe=True))
    bundle.submitted_boq.lines = [
        SubmittedBoqLine(
            line_id="boq-a",
            asset_type="pipe_run",
            description="Scope A",
            submitted_quantity=Decimal("10"),
            unit="m",
            scope="scope_a",
            allocated_asset_ids=[PIPE_1],
        ),
        SubmittedBoqLine(
            line_id="boq-b",
            asset_type="pipe_run",
            description="Scope B",
            submitted_quantity=Decimal("10"),
            unit="m",
            scope="scope_b",
            allocated_asset_ids=[PIPE_1],
        ),
    ]
    report = run_audit(AuditInputBundle.model_validate(bundle.model_dump()))
    disps = {f.asset_id: f.disposition for f in report.by_rule(RULE_BOQ_RECON)}
    assert disps == {"boq-a": "fail", "boq-b": "fail"}


def test_4_competing_unallocated_scopes_route_to_review_instead_of_reusing_full_total():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_second_pipe=True))
    bundle.submitted_boq.lines = [
        SubmittedBoqLine(
            line_id="boq-supply-unalloc",
            asset_type="pipe_run",
            description="Supply unallocated",
            submitted_quantity=Decimal("20"),
            unit="m",
            scope="supply",
        ),
        SubmittedBoqLine(
            line_id="boq-return-unalloc",
            asset_type="pipe_run",
            description="Return unallocated",
            submitted_quantity=Decimal("20"),
            unit="m",
            scope="return",
        ),
    ]
    report = run_audit(AuditInputBundle.model_validate(bundle.model_dump()))
    disps = {f.asset_id: f.disposition for f in report.by_rule(RULE_BOQ_RECON)}
    assert disps == {"boq-supply-unalloc": "review", "boq-return-unalloc": "review"}


def test_5_diameter_200mm_vs_20cm_matches_without_conflict():
    data = generate_mechanical_room(MechanicalRoomConfig(pipe_diameter_mm=200.0))[0].model_dump()
    pipe = next(a for a in data["graph"]["design_revisions"][0]["assets"] if a["asset_id"] == PIPE_1)
    sched_claim = next(c for c in pipe["claims"] if c["claim_id"] == "clm-p1-dia-sched")
    sched_claim["value"] = 20.0
    sched_claim["unit"] = "cm"
    report = run_audit(AuditInputBundle.model_validate(data))
    assert report.by_rule(RULE_SCHEDULE_DIAMETER) == []


def test_6_diameter_200mm_vs_200cm_flags_conflict_in_mm():
    data = generate_mechanical_room(MechanicalRoomConfig(pipe_diameter_mm=200.0))[0].model_dump()
    pipe = next(a for a in data["graph"]["design_revisions"][0]["assets"] if a["asset_id"] == PIPE_1)
    sched_claim = next(c for c in pipe["claims"] if c["claim_id"] == "clm-p1-dia-sched")
    sched_claim["value"] = 200.0
    sched_claim["unit"] = "cm"
    report = run_audit(AuditInputBundle.model_validate(data))
    dia = report.by_rule(RULE_SCHEDULE_DIAMETER)
    assert len(dia) == 1
    assert dia[0].disposition == "fail"
    assert (dia[0].expected_value, dia[0].observed_value) == (200.0, 2000.0)


@pytest.mark.parametrize("status", ["quarantined", "superseded"])
def test_7_inactive_lidar_evidence_never_passes_mode_c(status: str):
    data = generate_mechanical_room(
        MechanicalRoomConfig(pipe1_lateral_offset_mm=0.0, pipe1_uncertainty_mm=2.0)
    )[0].model_dump()
    for ev in data["graph"]["evidence_store"]["items"]:
        if ev["evidence_id"] == "ev-lidar-epoch1":
            ev["status"] = status
    report = run_audit(AuditInputBundle.model_validate(data))
    p1 = [f for f in report.by_asset(PIPE_1) if f.mode == "mode_c"]
    assert len(p1) == 1
    assert p1[0].rule_id == RULE_OBSERVABILITY_GATE
    assert p1[0].disposition == "review"
