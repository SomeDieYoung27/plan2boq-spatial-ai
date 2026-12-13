"""Run from the repo root at a42e86a or e35c5b3. All state is temporary."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import spatial_api.app as api
from spatial_api.store import AuditSessionStore
from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.models import AuditReport, make_finding_id
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def priced():
    return generate_mechanical_room(MechanicalRoomConfig(
        include_rate_card=True, submitted_pipe_boq_m=30))[0]


def test_distinct_ids_and_duplicate_rejection():
    assert make_finding_id("x", "A-B", "C") != make_finding_id("x", "A", "B-C")
    data = run_audit(priced()).model_dump()
    data["findings"].append(data["findings"][0])
    with pytest.raises(ValidationError, match="duplicate"):
        AuditReport.model_validate(data)


@pytest.mark.parametrize("case", ["sole", "explicit", "conflict", "foreign", "interleaved"])
def test_legacy_target_stays_bound_to_reviewed_run(tmp_path, monkeypatch, case):
    path = tmp_path / "two.sqlite"
    store = AuditSessionStore(path)
    writer = AuditSessionStore(path)
    monkeypatch.setattr(api, "SESSION_STORE", store)
    client = TestClient(api.app)
    b = priced()
    original = store.save_run(b, run_audit(b), 15)
    f = original.report.by_rule(RULE_BOQ_RECON)[0]
    assert f.cost_impact.amount == 1850
    newer = []

    def create_second():
        d = b.model_dump()
        d["rates"]["pipe_run"]["unit_rate"] *= 2
        changed = AuditInputBundle.model_validate(d)
        run = writer.save_run(changed, run_audit(changed), 15)
        assert run.report.by_rule(RULE_BOQ_RECON)[0].cost_impact.amount == 3700
        newer.append(run.run_id)

    if case == "interleaved":
        # Deterministic interleaving of two real stores. No synthetic count or run returned.
        count = store.count_runs_for_project

        def count_then_publish(project):
            result = count(project)
            if not newer:
                create_second()
            return result

        monkeypatch.setattr(store, "count_runs_for_project", count_then_publish)
    elif case != "sole":
        create_second()
    body = dict(finding_id=f.finding_id, reviewer_id="QS", decision="accepted")
    if case in {"explicit", "foreign"}:
        body["run_id"] = original.run_id
    project = "other" if case == "foreign" else b.project_id
    response = client.post(f"/api/v1/projects/{project}/decisions", json=body)
    if case == "conflict":
        assert response.status_code == 409
    elif case == "foreign":
        assert response.status_code == 404
    elif case != "interleaved" or response.status_code != 409:
        assert response.status_code == 200
        assert response.json()["run_id"] == original.run_id, (original.run_id, newer, response.json())
    for rid in newer:
        assert not writer.get_run(rid).report.reviewer_decisions
