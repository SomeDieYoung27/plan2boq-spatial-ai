"""Proposed Phase 0 regressions for plan2boq-spatial-ai at e7e4a93.

Run from the checkout with the project Python and pytest -c pyproject.toml
followed by this file's absolute path. The tests describe desired behavior.
The current implementation is expected to fail the regression cases.
Only pytest's temporary directory receives IFC exports.
"""
from copy import deepcopy

import ifcopenshell
import ifcopenshell.util.placement
import pytest
from pydantic import ValidationError

from audit_engine.mode_b import RULE_BOQ_RECON, RULE_SCHEDULE_DIAMETER
from audit_engine.mode_c import RULE_PIPE_LATERAL_OFFSET
from audit_engine.runner import run_audit
from core_bim.ifc_io import deterministic_ifc_guid, export_design_to_ifc4
from core_bim.projection import project_quantities
from synthetic_gen.mechanical_room import (
    AuditInputBundle, MechanicalRoomConfig, generate_mechanical_room,
)

PIPE = "asset-pipe-chw-s-01"


def scene(**kwargs):
    return generate_mechanical_room(MechanicalRoomConfig(**kwargs))[0].model_dump()


def pipe(data):
    assets = data["graph"]["design_revisions"][0]["assets"]
    return next(asset for asset in assets if asset["asset_id"] == PIPE)


def capture(data):
    return data["graph"]["observations"][0]


def audit(data):
    # Always validate the full input again. No unvalidated model_copy updates.
    return run_audit(AuditInputBundle.model_validate(data))


def test_control_two_pipes_and_known_uncertainty():
    report = audit(scene(pipe1_lateral_offset_mm=18, pipe1_uncertainty_mm=5))
    assert report.by_rule(RULE_BOQ_RECON)[0].expected_value == 20
    assert report.by_asset(PIPE)[0].disposition == "review"


@pytest.mark.parametrize("amount,expected", [(20, "fail"), (10, "pass")])
def test_split_lines_against_one_design_total(amount, expected):
    data = scene()
    lines = data["submitted_boq"]["lines"]
    lines[0]["submitted_quantity"] = amount
    lines.append(dict(lines[0], line_id="another-pipe-line"))
    findings = audit(data).by_rule(RULE_BOQ_RECON)
    dispositions = [f.disposition for f in findings if f.unit == "m"]
    assert dispositions and set(dispositions) == {expected}, dispositions


def test_feet_must_not_be_compared_directly_with_metres():
    data = scene()
    data["submitted_boq"]["lines"][0]["unit"] = "ft"
    try:
        findings = audit(data).by_rule(RULE_BOQ_RECON)
    except ValidationError:
        return  # Rejecting unsupported units at ingestion is also valid.
    assert any(f.disposition in ("fail", "review") for f in findings)


def test_quarantined_length_does_not_become_zero():
    data = scene(duplicate_pipe1_across_two_sheets=True, submitted_pipe_boq_m=10)
    claim = next(c for c in pipe(data)["claims"] if c["claim_id"] == "clm-p1-len-m104")
    claim["value"] = 12
    bundle = AuditInputBundle.model_validate(data)
    assert project_quantities(bundle.graph).quarantined
    findings = run_audit(bundle).by_rule(RULE_BOQ_RECON)
    assert any(f.disposition == "review" and f.unit == "m" for f in findings)


@pytest.mark.parametrize("key", ["uncertainty_mm", "registration_residual_mm"])
def test_missing_quality_metadata_needs_review(key):
    # The registration case should otherwise pass, so only the missing
    # registration metadata can trigger the review.
    data = scene(pipe1_lateral_offset_mm=14 if key == "uncertainty_mm" else 0,
                 pipe1_uncertainty_mm=3)
    capture(data)["observations"][0][key] = None
    if key == "uncertainty_mm":
        for ev in data["graph"]["evidence_store"]["items"]:
            if ev["source_type"] == "lidar":
                ev[key] = None
    findings = audit(data).by_asset(PIPE)
    assert [f.disposition for f in findings] == ["review"]


def test_disconnected_scan_is_reviewed_instead_of_aborting_audit():
    data = scene()
    frames = data["graph"]["frames"]["frames"]
    next(f for f in frames if f["frame_id"] == "scan_epoch_1")["parent_frame_id"] = None
    try:
        report = audit(data)
    except ValidationError:
        return  # A single-root registry can reject this at ingestion.
    assert report.by_asset(PIPE)[0].disposition == "review"


def test_cross_project_capture_is_rejected():
    data = scene()
    capture(data)["project_id"] = "unrelated-project"
    with pytest.raises(ValidationError):
        AuditInputBundle.model_validate(data)


def test_capture_local_observation_ids_do_not_collide_in_report():
    data = scene()
    second = deepcopy(capture(data))
    second["capture_id"] = "capture-t2"
    data["graph"]["observations"].append(second)
    try:
        report = audit(data)
    except ValidationError:
        return  # Enforcing global observation IDs is also valid.
    ids = [f.finding_id for f in report.findings]
    assert len(ids) == len(set(ids)), ids


@pytest.mark.parametrize("value", ["-1", "NaN", "unknown", True])
def test_invalid_numeric_dimensions_are_rejected_before_projection(value):
    data = scene()
    next(c for c in pipe(data)["claims"] if c["property_name"] == "length_m")["value"] = value
    with pytest.raises(ValidationError):
        AuditInputBundle.model_validate(data)


def test_manifest_lists_injected_mode_c_failure():
    bundle, manifest, _ = generate_mechanical_room(MechanicalRoomConfig(
        pipe1_lateral_offset_mm=24, pipe1_uncertainty_mm=3,
    ))
    assert run_audit(bundle).by_asset(PIPE)[0].disposition == "fail"
    actual = {(f.rule_id, f.asset_id, f.expected_disposition) for f in manifest.expected_items}
    assert (RULE_PIPE_LATERAL_OFFSET, PIPE, "fail") in actual


def test_smaller_schedule_diameter_keeps_plan_as_reference():
    findings = audit(scene(schedule_pipe1_diameter_mm=150)).by_rule(RULE_SCHEDULE_DIAMETER)
    # Proposed convention for this fixture: approved plan as expected, schedule as observed.
    assert (findings[0].expected_value, findings[0].observed_value) == (200, 150)


def test_ifc_pipe_placement_in_world_coordinates(tmp_path):
    data = scene()
    data["graph"]["frames"]["frames"].append({
        "frame_id": "local-room", "parent_frame_id": "world",
        "transform_to_parent": {"translation": (5.0, 0.0, 0.0)},
    })
    pipe(data)["coordinate_frame"] = "local-room"
    graph = AuditInputBundle.model_validate(data).graph
    start = graph.active_design().asset_by_id()[PIPE].geometry.start
    expected = graph.frames.transform_point(start, "local-room", "world")
    model = ifcopenshell.open(str(export_design_to_ifc4(graph, tmp_path / "local.ifc")))
    element = model.by_guid(deterministic_ifc_guid(PIPE))
    placement = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    body = next(r for r in element.Representation.Representations if r.RepresentationIdentifier == "Body")
    solid = body.Items[0]
    position = ifcopenshell.util.placement.get_axis2placement(solid.Position)
    assert (placement @ position)[0, 3] == pytest.approx(expected.x)
