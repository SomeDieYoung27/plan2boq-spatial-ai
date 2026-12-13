"""Phase 2B non-circular multi-site LiDAR perception benchmark regression tests."""
from __future__ import annotations

from pathlib import Path

from benchmarks.perception.lidar_benchmark import run_benchmark


def test_phase2b_multisite_lidar_perception_benchmark(tmp_path: Path):
    payload = run_benchmark(out_dir=tmp_path)
    agg = payload["aggregate"]
    sites = {s["site_id"]: s for s in payload["sites"]}

    # Scorecard artifacts written cleanly
    assert (tmp_path / "scorecard.json").exists()
    assert (tmp_path / "SCORECARD.md").exists()

    # Safety invariants: ZERO false passes and ZERO wrong-asset assignments across all 6 sites!
    assert agg["false_passes_on_known_violations"] == 0, sites
    assert agg["wrong_asset_assignments"] == 0, sites

    # Recall over scanned pipes should be 100%, while end-to-end recall honestly includes missed assets!
    assert agg["recall_over_scanned_pipes"] == 1.0, sites
    assert agg["end_to_end_recall_all_design_pipes"] < 1.0  # proves missed assets stay in denominator!

    # Observable automatic ICP sites achieve sub-4 mm pose & axis accuracy and catch violations
    for sid in ("site_dc_chiller_dev", "site_pump_skid_eval"):
        s = sites[sid]
        assert s["registration_status"] == "verified", s
        assert s["pose_translation_err_mm"] < 4.0, s
        assert s["pose_rotation_err_deg"] < 0.25, s
        assert s["axis_offset_mae_mm"] < 3.0, s
        assert s["radius_mae_mm"] < 2.5, s
        assert s["caught_violations"] == s["known_violations"], s

    # Both false-confidence traps MUST withhold verification (underdetermined + review, 0 false passes!)
    for trap_id in ("site_floor_only_trap_eval", "site_distant_walls_trap_eval"):
        t = sites[trap_id]
        assert t["registration_status"] == "underdetermined", t
        assert not t["pose_observable"], t
        assert t["false_passes"] == 0, t
        assert t["review_findings"] >= 1, t
