"""Phase 0 Week 3 acceptance tests: all 8 required deterministic Mode B & Mode C scenarios + negative controls."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from audit_engine.cli import main as cli_main
from audit_engine.mode_b import (
    RULE_BOQ_RECON,
    RULE_REVISION_SUPERSESSION,
    RULE_SCHEDULE_DIAMETER,
)
from audit_engine.mode_c import RULE_OBSERVABILITY_GATE, RULE_PIPE_LATERAL_OFFSET
from audit_engine.models import ReviewerDecision
from audit_engine.runner import run_audit
from synthetic_gen.mechanical_room import (
    MechanicalRoomConfig,
    assign_layout_family_split,
    generate_mechanical_room,
)


def test_case_1_one_10m_pipe_on_two_sheets_submitted_as_20m_flags_10m_excess():
    bundle, manifest, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=False,
            duplicate_pipe1_across_two_sheets=True,
            submitted_pipe_boq_m=20.0,
            include_observations=False,
            include_rate_card=True,
        )
    )
    report = run_audit(bundle)
    boq_f = [f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == "boq-line-chw-pipe"][0]
    assert boq_f.disposition == "fail"
    assert boq_f.expected_value == 10.0
    assert boq_f.observed_value == 20.0
    assert set(boq_f.evidence_ids) == {"ev-plan-m101-revb", "ev-plan-m104-revb"}
    assert boq_f.cost_impact is not None
    assert boq_f.cost_impact.amount == Decimal("1850.00")
    assert boq_f.cost_impact.currency == "USD"
    # Matches independent expected defect manifest
    assert any(m.rule_id == RULE_BOQ_RECON and m.expected_disposition == "fail" for m in manifest.expected_items)


def test_case_2_two_distinct_10m_parallel_runs_submitted_as_20m_passes():
    bundle, manifest, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=True,
            duplicate_pipe1_across_two_sheets=False,
            submitted_pipe_boq_m=20.0,
            include_observations=False,
        )
    )
    report = run_audit(bundle)
    boq_f = [f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == "boq-line-chw-pipe"][0]
    assert boq_f.disposition == "pass"
    assert boq_f.expected_value == 20.0
    assert boq_f.observed_value == 20.0
    assert boq_f.cost_impact is None
    assert manifest.expected_items == []


def test_case_3_schedule_and_active_plan_disagree_on_pipe_diameter():
    bundle, manifest, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            pipe_diameter_mm=200.0,
            schedule_pipe1_diameter_mm=250.0,
            include_observations=False,
        )
    )
    report = run_audit(bundle)
    dia_findings = report.by_rule(RULE_SCHEDULE_DIAMETER)
    assert len(dia_findings) == 1
    f = dia_findings[0]
    assert f.disposition == "fail"
    assert f.asset_id == "asset-pipe-chw-s-01"
    assert set(f.evidence_ids) == {"ev-plan-m101-revb", "ev-sched-m501-revb"}
    assert "REV-B" in f.summary and "200 mm" in f.summary and "250 mm" in f.summary
    assert any(m.rule_id == RULE_SCHEDULE_DIAMETER for m in manifest.expected_items)


def test_case_4_5_6_lateral_offset_inclusive_pass_inconclusive_review_and_fail():
    # Case 4: 15 mm ± 0 mm -> PASS (inclusive limit)
    b4, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=False,
            pipe1_lateral_offset_mm=15.0,
            pipe1_uncertainty_mm=0.0,
        )
    )
    r4 = run_audit(b4, allowed_lateral_offset_mm=15.0)
    f4 = [f for f in r4.by_rule(RULE_PIPE_LATERAL_OFFSET) if f.asset_id == "asset-pipe-chw-s-01"][0]
    assert f4.disposition == "pass"
    assert f4.location is not None

    # Case 5 (18 ± 5 mm -> REVIEW) and Case 6 (24 ± 3 mm -> FAIL) in one scene
    b56, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=True,
            pipe1_lateral_offset_mm=24.0,
            pipe1_uncertainty_mm=3.0,
            pipe2_lateral_offset_mm=18.0,
            pipe2_uncertainty_mm=5.0,
        )
    )
    r56 = run_audit(b56, allowed_lateral_offset_mm=15.0)
    f_p1 = [f for f in r56.by_rule(RULE_PIPE_LATERAL_OFFSET) if f.asset_id == "asset-pipe-chw-s-01"][0]
    f_p2 = [f for f in r56.by_rule(RULE_PIPE_LATERAL_OFFSET) if f.asset_id == "asset-pipe-chw-r-02"][0]
    assert f_p1.disposition == "fail"
    assert f_p2.disposition == "review"


def test_case_7_occluded_poor_registration_or_missing_frame_requests_review_never_fail_or_pass():
    # Occluded
    b_occl, _, _ = generate_mechanical_room(MechanicalRoomConfig(pipe2_occlusion_ratio=0.85))
    r_occl = run_audit(b_occl)
    f_occl = [f for f in r_occl.by_rule(RULE_OBSERVABILITY_GATE) if f.asset_id == "asset-pipe-chw-r-02"][0]
    assert f_occl.disposition == "review"

    # Poor registration
    b_reg, _, _ = generate_mechanical_room(MechanicalRoomConfig(pipe2_registration_residual_mm=25.0))
    r_reg = run_audit(b_reg)
    f_reg = [f for f in r_reg.by_rule(RULE_OBSERVABILITY_GATE) if f.asset_id == "asset-pipe-chw-r-02"][0]
    assert f_reg.disposition == "review"

    # Missing frame
    b_frm, _, _ = generate_mechanical_room(MechanicalRoomConfig(pipe2_missing_frame=True))
    r_frm = run_audit(b_frm)
    f_frm = [f for f in r_frm.by_rule(RULE_OBSERVABILITY_GATE) if f.asset_id == "asset-pipe-chw-r-02"][0]
    assert f_frm.disposition == "review"


def test_case_8_superseded_revision_stays_visible_and_excluded_from_active_quantities():
    bundle, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=False,
            pipe_length_m=10.0,
            include_superseded_rev_a=True,
            superseded_pipe1_length_m=12.0,
            submitted_pipe_boq_m=10.0,
            include_observations=False,
        )
    )
    # Prior evidence remains visible in EvidenceStore
    assert "ev-plan-m101-reva" in bundle.graph.evidence_store.by_id()
    assert not bundle.graph.evidence_store.is_active("ev-plan-m101-reva")

    report = run_audit(bundle)
    boq_f = [f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == "boq-line-chw-pipe"][0]
    assert boq_f.disposition == "pass"
    assert boq_f.expected_value == 10.0
    sup_f = report.by_rule(RULE_REVISION_SUPERSESSION)
    assert len(sup_f) == 1
    assert sup_f[0].evidence_ids == ["ev-plan-m101-reva"]


def test_clean_negative_control_cost_gating_reviewer_separation_reproducibility_and_cli(tmp_path: Path):
    # Clean negative control: zero failures, zero reviews, no unpriced cost_impact
    b1, m1, c1 = generate_mechanical_room(MechanicalRoomConfig(seed=42, include_rate_card=False))
    b2, m2, c2 = generate_mechanical_room(MechanicalRoomConfig(seed=42, include_rate_card=False))
    r1 = run_audit(b1)
    r2 = run_audit(b2)

    assert r1.counts()["fail"] == 0
    assert r1.counts()["review"] == 0
    assert all(f.cost_impact is None for f in r1.findings)
    assert m1.expected_items == []
    # Exact deterministic reproducibility
    assert r1.model_dump_json() == r2.model_dump_json()
    assert (c1 == c2).all()
    assert assign_layout_family_split("dc_mech_chw_room_v1") == assign_layout_family_split("dc_mech_chw_room_v1")

    # Reviewer decision stays strictly separate from deterministic AuditFinding
    r1.reviewer_decisions.append(
        ReviewerDecision(finding_id=r1.findings[0].finding_id, reviewer_id="qs-01", decision="accepted")
    )
    assert len(r1.reviewer_decisions) == 1

    # Single-command CLI exit gate (replayable inputs separated from ground truth)
    out_dir = tmp_path / "cli_run"
    assert cli_main(["--out", str(out_dir), "--seed", "42"]) == 0
    for fname in [
        "mechanical_room.ifc",
        "audit_report.json",
        "ifc_roundtrip.json",
        "inputs/input_bundle.json",
        "inputs/plan_sheet.json",
        "inputs/schedule_table.json",
        "inputs/submitted_boq.json",
        "inputs/mechanical_room_scan.ply",
        "ground_truth/expected_manifest.json",
    ]:
        assert (out_dir / fname).exists(), fname
