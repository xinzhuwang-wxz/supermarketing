"""Read-only receipt metadata, model settings and human citation checks."""

import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException, Response
import pytest

from easel import manuscript_edits as edits
from easel.harnesses import dsh_model_config as config
from easel.manuscripts import Conflict
from web import app as web


def test_receipt_scopes_and_incomplete_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(web, "OPERATING_ACCOUNTS", SimpleNamespace(get=lambda _: {"bindingGeneration": 1}))
    monkeypatch.setattr(web.chat_generation, "current_account", lambda _, req: req.account)
    log = web._job_event_file("turn")
    log.parent.mkdir()
    session = "smc_account_1_local"
    owner = dict(turn_id="turn", session_id=session, request_id=str(uuid4()),
                 generationAccount=dict(accountId="account", bindingGeneration=1),
                 admissionRoute=dict(protocol="openai", endpoint="private", model="private",
                                     revision="a" * 64, imageInput=True))
    record = log.with_suffix(".owner.json")
    record.write_text(json.dumps(owner))
    token = dict(id=1, event="token", data="private")
    done = dict(id=2, event="done", data=dict(sessionKey=session))

    def lookup(account="account", key=session):
        response = Response()
        result = web.api_chat_receipt("turn", key, SimpleNamespace(account=account, headers={}), response)
        assert "no-store" in response.headers["cache-control"]
        return result

    log.write_text(json.dumps(done))
    assert lookup()["state"] == "pending"
    log.write_text(json.dumps(token) + "\n" + json.dumps(done))
    result = lookup()
    assert result["state"] == "done" and result["requestId"] == owner["request_id"]
    assert "private" not in json.dumps(result) and "text" not in result
    for options in (dict(account="other"), dict(key="different")):
        with pytest.raises(HTTPException):
            lookup(**options)
    owner["generationAccount"]["bindingGeneration"] = 2
    record.write_text(json.dumps(owner))
    with pytest.raises(HTTPException):
        lookup()
    owner.pop("generationAccount")
    record.write_text(json.dumps(owner))
    with pytest.raises(HTTPException):
        lookup()


def test_address_change_requires_new_key_and_forgets_image_input(monkeypatch):
    monkeypatch.setattr(config, "_choices", lambda *_: set(config.PROTOCOLS.values()))
    previous = dict(baseURL="https://first.invalid", api="openai-completions",
                    models=[dict(id="model", input=["text", "image"])])
    state = dict(writable=True, provider_ns={"schema": {}}, default_ns={"value": {}},
                 profiles={}, providers={config.PREFIX + "sample": previous}, credentials={})
    row = dict(name="sample", model="model", baseUrl="https://second.invalid")
    with pytest.raises(config.DSHModelConfigError):
        config._plan(state, [row])
    ops, _, _ = config._plan(state, [dict(row, key=uuid4().hex)])
    assert "input" not in ops[0]["value"]["models"][0]


def test_source_confirmation_bound_to_exact_manual_resolution():
    variant = dict(id="copy", revision=1, title="Notice", body="Open", status="draft")
    item = dict(id="original", variants=[variant])
    edits.apply_edit(item, "copy", actor="first", request_id="edit", base_revision=1, body="Closed")
    citation = "出处：https://example.invalid/reference"
    receipt = edits.apply_edit(item, "copy", actor="second", request_id="cite", base_revision=1,
                               body="Open\n" + citation)
    assert receipt["status"] == "conflict"
    args = dict(actor="editor", request_id="resolution", base_revision=receipt["revision"],
                conflict_id="cite", decision="manual", title="Notice", body="Closed\n" + citation)
    with pytest.raises(Conflict):
        edits.resolve_edit(item, "copy", **args)
    result = edits.resolve_edit(item, "copy", **args, source_checked=True)
    assert edits.resolve_edit(item, "copy", **args, source_checked=True) == result
    with pytest.raises(Conflict):
        edits.resolve_edit(item, "copy", **dict(args, body="Different"), source_checked=True)
