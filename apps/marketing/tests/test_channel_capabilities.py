"""Local path projection never upgrades manual handoff to a platform submission."""
from easel import channel_capabilities
from easel.operating_accounts import AccountDirectory
from easel.scheduled_effects import ScheduleStore
from uuid import uuid4


def test_douyin_work_paths_keep_manual_delivery(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    platforms = {"douyin": {"name": "抖音"}}
    account = directory.command(str(uuid4()), dict(action="create", platform="douyin", displayName="甲"), platforms)
    result = channel_capabilities.matrix(ScheduleStore(directory), platforms, account["accountId"])
    row = result["platforms"][0]["bindings"][0]
    assert len(row["actions"]) == 8
    paths = row["workPaths"]
    assert set(paths) == {"research", "create", "publish", "feedback"}
    assert paths["research"]["status"] == "本地选题"
    assert paths["publish"]["status"] == "仅人工交付"
    assert "图文、文本" in paths["create"]["next"]
    assert paths["feedback"]["status"] == "人工记录"
    assert all(item["next"] for item in paths.values())
