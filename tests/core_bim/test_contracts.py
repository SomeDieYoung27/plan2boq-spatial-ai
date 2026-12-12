"""Schema invariant probes, measurement projection dedup/quarantine, and IfcOpenShell IFC4 round-trip tests."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core_bim.evidence import Evidence, EvidenceStore
from core_bim.graph import (
    AssetIdentityGraph,
    DesignAsset,
    DesignGraph,
    LevelDef,
    Observation,
    ObservationGraph,
    PropertyClaim,
)
from core_bim.ifc_io import deterministic_ifc_guid, export_design_to_ifc4, round_trip_read_ifc4
from core_bim.projection import project_quantities
from geometry.frames import CoordinateFrame, FrameRegistry
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Point3D
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def test_schema_rejects_all_five_probed_weaknesses():
    # 1. Out-of-range confidence (1.5) & negative uncertainty rejected
    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="ev-1",
            source_type="pdf",
            source_id="M-101",
            source_revision="R1",
            extraction_method="vector_cad",
            confidence=1.5,
        )
    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="ev-1",
            source_type="pdf",
            source_id="M-101",
            source_revision="R1",
            extraction_method="vector_cad",
            confidence=0.9,
            uncertainty_mm=-1.0,
        )

    # 2. Duplicate evidence_id rejected
    ev = Evidence(
        evidence_id="ev-dup",
        source_type="pdf",
        source_id="M-101",
        source_revision="R1",
        extraction_method="vector_cad",
        confidence=0.95,
    )
    with pytest.raises(ValidationError):
        EvidenceStore(items=[ev, ev])

    # 3. Bare numeric value cannot silently become a PropertyClaim; non-positive dimensions rejected
    with pytest.raises(ValidationError):
        DesignAsset(
            asset_id="a1",
            asset_type="pipe_run",
            tag="P1",
            level_id="L0",
            coordinate_frame="world",
            geometry=CylinderSegment3D(start=Point3D(x=0, y=0, z=0), end=Point3D(x=1, y=0, z=0), radius_m=0.1),
            claims=[10.0],  # type: ignore[list-item]
        )
    with pytest.raises(ValidationError):
        PropertyClaim(
            claim_id="c1",
            property_name="length_m",
            value=0.0,
            unit="m",
            origin="measured",
            evidence_id="ev-dup",
        )

    # 4. Arbitrary dict geometry rejected
    with pytest.raises(ValidationError):
        DesignAsset(
            asset_id="a1",
            asset_type="slab",
            tag="S1",
            level_id="L0",
            coordinate_frame="world",
            geometry={"x": 1, "y": 2},  # type: ignore[arg-type]
        )

    # 5. Duplicate asset_id & nonexistent level_id rejected
    box = BoxSolid3D(center=Point3D(x=0, y=0, z=0), size_x=1, size_y=1, size_z=1)
    a1 = DesignAsset(asset_id="same-id", asset_type="slab", tag="S1", level_id="L0", coordinate_frame="world", geometry=box)
    a2 = DesignAsset(asset_id="same-id", asset_type="slab", tag="S2", level_id="L0", coordinate_frame="world", geometry=box)
    with pytest.raises(ValidationError):
        DesignGraph(
            project_id="P1",
            design_revision="R1",
            levels=[LevelDef(level_id="L0", name="L0", elevation_m=0.0)],
            assets=[a1, a2],
        )
    bad_level = DesignAsset(
        asset_id="a-bad", asset_type="slab", tag="S1", level_id="L999", coordinate_frame="world", geometry=box
    )
    with pytest.raises(ValidationError):
        DesignGraph(
            project_id="P1",
            design_revision="R1",
            levels=[LevelDef(level_id="L0", name="L0", elevation_m=0.0)],
            assets=[bad_level],
        )


def test_projection_deduplicates_two_sheets_counts_two_pipes_and_quarantines_ambiguous():
    # One 10 m pipe drawn on two sheets -> 10 m once, linking both evidence IDs
    bundle_dup, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            include_second_pipe=False,
            duplicate_pipe1_across_two_sheets=True,
            include_observations=False,
        )
    )
    proj_dup = project_quantities(bundle_dup.graph)
    assert proj_dup.total_by_property("pipe_run", "length_m") == Decimal("10.0")
    pipe_row = [r for r in proj_dup.rows if r.asset_type == "pipe_run"][0]
    assert set(pipe_row.active_evidence_ids) == {"ev-plan-m101-revb", "ev-plan-m104-revb"}

    # Two distinct 10 m parallel pipes -> 20 m
    bundle_two, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(include_second_pipe=True, include_observations=False)
    )
    proj_two = project_quantities(bundle_two.graph)
    assert proj_two.total_by_property("pipe_run", "length_m") == Decimal("20.0")

    # Ambiguous observation matching 2 candidate pipes -> explicitly quarantined
    ambig_obs = Observation(
        observation_id="obs-ambig-1",
        sensor_tier="survey_controlled",
        matched_asset_id=None,
        candidate_asset_ids=["asset-pipe-chw-s-01", "asset-pipe-chw-r-02"],
        coordinate_frame="scan_epoch_1",
        evidence_ids=["ev-plan-m101-revb"],
    )
    g = bundle_two.graph.model_copy(
        update={
            "observations": [
                ObservationGraph(project_id=bundle_two.project_id, capture_id="cap-ambig", observations=[ambig_obs])
            ]
        }
    )
    proj_ambig = project_quantities(g)
    assert len(proj_ambig.quarantined) == 1
    assert proj_ambig.quarantined[0].item_id == "obs-ambig-1"


def test_ifc4_export_and_round_trip_preserves_ids_and_geometry(tmp_path: Path):
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    ifc_path = export_design_to_ifc4(bundle.graph, tmp_path / "mech_room.ifc")
    assert ifc_path.exists()

    rt = round_trip_read_ifc4(ifc_path)
    assert rt.schema_name == "IFC4"
    assert rt.validation_errors == []

    by_asset = {e.asset_id: e for e in rt.elements}
    expected_assets = {
        "asset-slab-01": "IfcSlab",
        "asset-pipe-chw-s-01": "IfcPipeSegment",
        "asset-pipe-chw-r-02": "IfcPipeSegment",
        "asset-valve-chw-v-01": "IfcValve",
        "asset-pump-pmp-01": "IfcPump",
    }
    for aid, ifc_cls in expected_assets.items():
        assert aid in by_asset
        assert by_asset[aid].ifc_class == ifc_cls
        assert by_asset[aid].global_id == deterministic_ifc_guid(aid)

    assert by_asset["asset-pipe-chw-s-01"].length_m == pytest.approx(10.0, abs=1e-4)
    assert by_asset["asset-pipe-chw-s-01"].diameter_mm == pytest.approx(200.0, abs=1e-3)
    assert by_asset["asset-slab-01"].volume_m3 == pytest.approx(12.0 * 8.0 * 0.30, abs=1e-4)
