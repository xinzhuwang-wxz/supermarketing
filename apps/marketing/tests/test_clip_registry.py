from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest

from easel.operating_accounts import AccountDirectory
from easel.skills_flow import FlowService, clip


@pytest.fixture()
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    monkeypatch.setenv("SUPERMARKETING_RUNTIME_DIR", str(tmp_path / "runtime"))
    accounts = AccountDirectory(tmp_path)
    key = accounts.command(
        str(uuid4()),
        dict(action="create", platform="douyin", displayName="测试"),
        {"douyin"},
    )["accountId"]
    svc = FlowService(SimpleNamespace(OPERATING_ACCOUNTS=accounts))
    return svc, key, svc.account(key)


def cmd(action, **fields):
    return dict(action=action, requestId=uuid4().hex, **fields)


def test_strict_registry(service):
    svc, key, generation = service
    original = svc.catalog(key)["clip"]["declaration"]
    for field in (
        dict(inputs=["image"]),
        dict(outputs=[]),
        dict(cost=1),
        dict(version=8),
        dict(permissions=[]),
        dict(path="/tmp/anything"),
        dict(script="ignored"),
    ):
        with pytest.raises(HTTPException, match="不兼容"):
            svc.execute(
                key,
                cmd(
                    "registerClip",
                    generation=generation,
                    expected=0,
                    contract=original | field,
                ),
            )
    with pytest.raises(HTTPException, match="绑定"):
        svc.execute(
            key,
            cmd(
                "registerClip", generation=generation + 1, expected=0, contract=original
            ),
        )
    register = cmd("registerClip", generation=generation, expected=0, contract=original)
    result = svc.execute(key, register)
    assert svc.execute(key, register) == result
    with pytest.raises(HTTPException, match="重复登记"):
        svc.execute(key, register | dict(requestId=uuid4().hex))
    assert clip.KIND not in {p["kind"] for p in svc.catalog("")["plugins"]}


def test_active_and_historical_flow(service, monkeypatch):
    svc, key, generation = service
    monkeypatch.setattr(
        clip.media_capabilities,
        "media_capabilities",
        lambda _: {
            "tools": {
                "ffprobe": {"state": "ready", "version": "test"},
                "ffmpeg": {"state": "ready", "version": "test"},
            }
        },
    )
    register = cmd(
        "registerClip",
        generation=generation,
        expected=0,
        contract=clip.plugin().declaration(),
    )
    svc.execute(key, register)
    graph = {
        "nodes": [
            dict(id="start", kind="trigger"),
            dict(id="gate", kind="human"),
            dict(id="check", kind=clip.KIND),
        ],
        "edges": [
            dict(id="a", source="start", target="gate"),
            dict(id="b", source="gate", target="check"),
        ],
    }
    flow = svc.execute(key, cmd("save", name="检查", graph=graph))["flow"]
    flow = svc.execute(
        key, cmd("activate", flowId=flow["id"], revision=flow["revision"])
    )["flow"]
    launch = cmd("run", flowId=flow["id"], revision=flow["revision"])
    wait = svc.execute(key, launch)["run"]
    assert wait["status"] == "waiting"
    drop = cmd("uninstallClip", generation=generation, expected=1)
    with pytest.raises(HTTPException, match="在途"):
        svc.execute(key, drop)
    svc.execute(key, cmd("cancel", runId=wait["id"]))
    svc.execute(key, drop)
    with pytest.raises(HTTPException, match="卸载"):
        svc.execute(key, launch | dict(requestId=uuid4().hex))
    svc.execute(key, register | dict(requestId=uuid4().hex, expected=2))
    with pytest.raises(HTTPException, match="登记已更换"):
        svc.execute(key, launch | dict(requestId=uuid4().hex))
    assert svc.execute(key, launch)["run"]["snapshot"] == wait["snapshot"]
    bad = svc.execute(
        key,
        cmd(
            "trialClip",
            expected=3,
            generation=generation,
            inputs=dict(
                assetId="item", assetVersion=1, accessVersion="v1", start="one", end=2
            ),
        ),
    )["run"]
    assert "起止秒数" in bad["error"]
