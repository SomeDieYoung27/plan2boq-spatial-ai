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

    # Safety invariants: ZERO false passes, ZERO wrong-asset assignments, ZERO FP cylinders across all 9 sites!
    assert agg["false_passes_on_known_violations"] == 0, sites
    assert agg["wrong_asset_assignments"] == 0, sites
    assert agg["false_positive_cylinders"] == 0, sites

    # Separate held-out eval summary (never pooling dev & eval or letting traps inflate verified recall)
    ev = payload["eval_summary"]
    assert ev["verified_recall_scanned_pipes"] == 1.0, ev
    assert ev["verified_recall_all_design_pipes"] < 1.0, ev
    assert ev["partitions"]["automatic_icp"]["site_count"] == 2, ev

    # Recall over scanned pipes should be 100%, while end-to-end recall honestly includes missed assets!
    assert agg["recall_over_scanned_pipes"] == 1.0, sites
    assert agg["end_to_end_recall_all_design_pipes"] < 1.0  # proves missed assets stay in denominator!

    # Observable automatic ICP sites achieve sub-4 mm pose & axis accuracy and catch violations
    for sid in ("site_dc_chiller_dev", "site_pump_skid_eval", "site_substation_icp_eval"):
        s = sites[sid]
        assert s["registration_status"] == "verified", s
        assert s["pose_translation_err_mm"] < 4.0, s
        assert s["pose_rotation_err_deg"] < 0.25, s
        assert s["axis_offset_mae_mm"] < 3.0, s
        assert s["radius_mae_mm"] < 2.5, s
        assert s["caught_violations"] == s["known_violations"], s

    # Dense 80 mm rack with BOTH neighboring 60 mm pipes visible achieves exact 2-pipe fit
    dense_both = sites["site_dense_both_visible_eval"]
    assert dense_both["cylinders_fitted"] == 2, dense_both
    assert dense_both["axis_offset_mae_mm"] < 3.0, dense_both
    assert dense_both["radius_mae_mm"] < 2.5, dense_both

    # All 3 false-confidence traps MUST withhold verification (review, 0 false passes!)
    for trap_id in (
        "site_floor_only_trap_eval",
        "site_distant_walls_trap_eval",
        "site_symmetric_room_trap_eval",
    ):
        t = sites[trap_id]
        assert t["registration_status"] in {"underdetermined", "globally_ambiguous"}, t
        assert not t["pose_observable"], t
        assert t["false_passes"] == 0, t
        assert t["review_findings"] >= 1, t
