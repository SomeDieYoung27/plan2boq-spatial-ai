"""Follow-up probes for 165c3b8. From the repo root use pytest -c pyproject.toml <this file>."""
import pytest

from audit_engine.mode_b import RULE_BOQ_RECON, RULE_SCHEDULE_DIAMETER
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def scene():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    return bundle.model_dump()


def audit(data):
    return run_audit(AuditInputBundle.model_validate(data))


@pytest.mark.parametrize("metres,expected", [(10, "pass"), (20, "fail")])
def test_scoped_lines_use_only_their_allocated_pipes(metres, expected):
    data = scene()
    lines = data["submitted_boq"]["lines"]
    first = next(line for line in lines if line["asset_type"] == "pipe_run")
    first.update(scope="supply", allocated_asset_ids=["asset-pipe-chw-s-01"],
                 submitted_quantity=metres)
    lines.append(dict(first, line_id="return-line", scope="return",
                      allocated_asset_ids=["asset-pipe-chw-r-02"]))
    rows = [f for f in audit(data).by_rule(RULE_BOQ_RECON) if f.unit == "m"]
    result = [(f.expected_value, f.observed_value, f.disposition) for f in rows]
    assert result == [(10, metres, expected)] * 2


@pytest.mark.parametrize("value,unit,conflict", [(200, "mm", False), (20, "cm", False),
                                                  (200, "cm", True)])
def test_diameters_are_compared_in_millimetres(value, unit, conflict):
    data = scene()
    assets = data["graph"]["design_revisions"][0]["assets"]
    claim = next(c for a in assets for c in a["claims"] if c["claim_id"] == "clm-p1-dia-sched")
    claim.update(value=value, unit=unit)
    findings = audit(data).by_rule(RULE_SCHEDULE_DIAMETER)
    assert bool(findings) == conflict, [f.summary for f in findings]
    if conflict:
        assert findings[0].observed_value == pytest.approx(2000)


@pytest.mark.parametrize("status", ["quarantined", "superseded"])
def test_inactive_scan_alone_cannot_support_a_metric_pass(status):
    data = scene()
    scan = next(e for e in data["graph"]["evidence_store"]["items"] if e["source_type"] == "lidar")
    scan["status"] = status
    findings = audit(data).by_asset("asset-pipe-chw-s-01")
    # Historical data may be excluded or explicitly marked for review.
    assert all(f.disposition == "review" for f in findings if f.mode == "mode_c"), [
        f.summary for f in findings
    ]
