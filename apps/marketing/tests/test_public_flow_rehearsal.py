"""Local-only regression checks for trial replay and experiment visibility."""

from copy import deepcopy

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from easel import rsi_flow, rsi_monitor
from easel.skills_flow.rehearsal import prepare
from web import skills_flow


def test_same_time_feedback_correction_and_blind_review():
    row = dict(runId="run", classification="operational", at="2025-01-01T00:00:00Z",
               revoked=False, kind="edit", costFen=None)
    data = dict(feedback=[dict(row, id="comment", kind="reader"),
                          dict(row, id="correction", costFen=0), dict(row, id="initial")])
    current = rsi_monitor.baseline_entries(data, 0)
    assert [f["baselineStatus"] for f in rsi_flow.audit_feedback(data, current)] == [
        "unverified", "included", "superseded"]
    baseline = rsi_flow.summary(list(current.values()))
    assert baseline["count"] == 1 and baseline["costFen"] == 0
    data["feedback"][1]["revoked"] = True
    restored = rsi_monitor.baseline_entries(data, 0)
    assert rsi_flow.summary(list(restored.values()))["missingCosts"] == 1
    frozen = dict(scope=dict(version=1), feedbackIds=["initial"], baselineSnapshot=baseline)
    trial = dict(frozen=frozen, state="blind", session="author")
    hidden = rsi_flow.public(trial, "reviewer")
    assert "baselineSnapshot" not in hidden and "feedbackIds" not in hidden
    assert rsi_flow.public(trial, "author")["baselineSnapshot"] == baseline


def test_rehearsal_respects_binding_policy_and_manual_steps():
    graph = dict(nodes=[dict(id="start", kind="trigger"), dict(id="copy", kind="copy.text"),
                        dict(id="review", kind="human")],
                 edges=[dict(id="a", source="start", target="copy"),
                        dict(id="b", source="start", target="review")])
    nodes = {n["id"]: dict(kind=n["kind"], permissions=[], effect="read") for n in graph["nodes"]}
    original = dict(id="original", trial=True, source="ui", flowId="local", bindingGeneration=2,
                    status="completed", inputs={"title": "Draft"}, inputDigest="sample", policies={},
                    snapshot=dict(digest="draft", graph=graph, nodes=nodes))
    trial = deepcopy(original)
    trial["inputs"] = {}
    prepare(original, trial, "copy")
    assert trial["rehearsal"]["reusable"] == ["start"]
    assert trial["inputs"] == original["inputs"]
    trial["policies"]["draft"] = {"changed": True}
    prepare(original, trial, "copy")
    assert not trial["rehearsal"]["reusable"]
    trial["bindingGeneration"] += 1
    with pytest.raises(HTTPException) as wrong_generation:
        prepare(original, trial, "copy")
    assert wrong_generation.value.status_code == 403


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_delegation_cannot_enter_editor(method):
    app = FastAPI()
    app.include_router(skills_flow.routes(None))
    body = {"json": {"action": "trial"}} if method == "POST" else {}
    with TestClient(app) as client:
        response = client.request(method, "/api/skills-flow", headers={"X-Flow-Grant": "example"}, **body)
    assert response.status_code == 403
