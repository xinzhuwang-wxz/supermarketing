"""Offline strategy provenance and calendar review safeguards."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from easel import content_strategy as strategy
from easel import marketing_signals as signals
from easel.feedback_observations import Feedback
from easel.manuscript_edits import record_revision
from web.manuscript_feedback import reviewed_revision


def test_strategy_origin_is_visible_only_to_original_binding(tmp_path, monkeypatch):
    plan = strategy.Plan(
        package=1, goal="Visits", audience="Readers", role="Guide", success="Reads",
        production=20, review=5, cents=0, topics=["News", "Tips"], selected=[1],
        formats=[dict(name="Text", production=20, review=5, cents=0, materials="Notes")],
        reason="Capacity",
    )
    estimate = strategy.estimate(plan, None)
    assert not estimate["issues"] and estimate["totals"]["production"] == 20
    assert strategy.estimate(plan.model_copy(update={"selected": [0, 1]}), None)["issues"]
    brief = SimpleNamespace(accountId="local", bindingGeneration=2, ideaRevision=1,
                            strategy=strategy.Origin(version=1, candidate=1))
    monkeypatch.setattr(strategy, "package", lambda *_: {"version": 1})
    with signals.signal_database(tmp_path) as db:
        db.execute("INSERT INTO campaign(id) VALUES ('campaign')")
        db.execute("INSERT INTO content_strategy VALUES ('local',2,1,?)",
                   (json.dumps(dict(version=1, plan=plan.model_dump())),))
        args = db, None, {"accountId": "local"}, brief, "campaign"
        strategy.link(*args)
        strategy.link(*args, replay=True)
        assert strategy.origins(db, "local", 2)["campaign"]["candidate"] == 1
        assert strategy.origins(db, "local", 3) == {}
        assert strategy.origins(db, "other", 2) == {}
        brief.strategy = strategy.Origin(version=1, candidate=0)
        with pytest.raises(HTTPException):
            strategy.link(*args, replay=True)


def test_calendar_requires_matching_reviewed_body():
    row = dict(id="version", revision=1, status="reviewed", reviewedAt="review", body="Original")
    item = dict(id="draft", variants=[row])
    record_revision(item, row)
    row.update(revision=2, status="published")
    assert reviewed_revision(item, row) == 1
    row["body"] = "Changed"
    assert reviewed_revision(item, row) is None


def test_calendar_receipt_replays_and_rejects_changed_evidence(tmp_path):
    feedback = Feedback(SimpleNamespace(root=tmp_path))
    snapshot = dict(manuscriptVariantId="version", manuscriptRevision=2, platform="sample",
                    workLink="local-example", source="simulation", evidence="Note")
    receipt = feedback.publish_manuscript("local", snapshot, lambda: None)
    assert receipt["platformVerification"] is None
    assert feedback.publish_manuscript("local", snapshot, lambda: None) == receipt
    with pytest.raises(HTTPException) as denied:
        feedback.publish_manuscript("local", dict(snapshot, evidence="Replaced"), lambda: None)
    assert denied.value.status_code == 409
