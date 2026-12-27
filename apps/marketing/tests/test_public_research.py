"""Independent observation studies never become operational run feedback."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from easel import rsi_flow, rsi_publication as research
from web import rsi


def test_no_receipt_allows_only_independent_study(tmp_path, monkeypatch):
    app = SimpleNamespace(OUTPUTS_DIR=tmp_path)
    pub = dict(manuscriptId="missing", accountId="local")
    ref = dict(reportId="report", observationId="observation", basis="simulation")
    monkeypatch.setattr(research, "evidence", lambda *_: (ref.copy(), pub))
    scope = dict(accountId="local", bindingGeneration=1)
    source = research.resolve(None, app, "local", 1, ref)
    assert source["origin"] is None
    data = dict(scope=scope, feedback=[])
    body = dict(sourceDigest=source["digest"], author="Editor", note="Timing", hypothesis="Shorten intro")
    with pytest.raises(HTTPException) as denied:
        research.record(None, app, data, dict(body, mode="linked"), "author")
    assert denied.value.status_code == 409
    for _ in range(2):
        research.record(None, app, data, dict(body, mode="study"), "author")
    assert len(data["research"]) == 1 and not data["feedback"]
    item = data["research"][0]
    assert item["synthetic"] and "session" not in research.visible(item)
    ref["basis"] = "manual"
    assert research.issue(None, scope, item)


def test_research_author_cannot_review_and_reviewer_sees_no_proposal():
    row = dict(frozen=dict(scope=dict(version=1), research={"id": "study"}),
               session="owner", researchSession="author", state="blind")
    assert not rsi_flow.public(row, "author")["canReview"]
    public = rsi_flow.public(row, "independent")
    assert public["canReview"] and "research" not in public and "researchSession" not in public


def test_delegation_cannot_preview_publication_research():
    route = next(r for r in rsi.routes(None).routes if r.path.endswith("/work-source"))
    request = SimpleNamespace(headers={"X-Flow-Grant": "local"})
    response = Response()
    with pytest.raises(HTTPException) as denied:
        route.endpoint(request, response, "local", 1, "work", "report", "observation")
    assert denied.value.status_code == 403
    assert response.headers["Cache-Control"] == "no-store"
