"""Isolated local authorization lifecycle. No platform sessions or secrets."""
from datetime import datetime, timezone
import json
import time
from uuid import uuid4

from fastapi import HTTPException
import pytest

from easel import account_auth
from easel.operating_accounts import AccountDirectory
from scripts import channel_access as cli

SUBJECTS = {"douyin": "123467", "bilibili": "126784", "xiaohongshu": "Alice_92", "juejin": "712345",
            "wechat-oa": "gh_case123", "weixin-channels": "alice@finder", "twitter-x": "@Abc_DEF",
            "kuaishou": "123499", "zhihu": "test-Xiao"}
FUTURE = int(time.time()) + 604800


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / "operations"
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(root))
    monkeypatch.setenv("SUPERMARKETING_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("SUPERMARKETING_RUN_FIXTURES", raising=False)
    monkeypatch.delenv("SUPERMARKETING_RESTORE_ANCHOR_SHA256", raising=False)
    return AccountDirectory(tmp_path)


def create(directory, platform="wechat-oa"):
    return directory.command(str(uuid4()), {"action": "create", "platform": platform, "displayName": "同名"},
                             {platform: {}})["accountId"]


def args(directory, owner, op, action=None, until=None, apply=True, scope="live"):
    account = directory.get(owner)
    values = [op, "--scope", scope, "--operations", str(directory.root), "--account", owner, "--generation",
              str(account["bindingGeneration"]), "--platform", account["platform"]]
    if until:
        values += ["--until", datetime.fromtimestamp(until, timezone.utc).isoformat()]
    if action:
        values += ["--action", action]
    return cli.arguments(values + (["--apply"] if apply else []))


def run(monkeypatch, spec, subject=None, callback=None):
    def confirm(prompt):
        if callback:
            callback()
        return prompt.split("输入 ")[1].split(" 确认")[0]

    monkeypatch.setattr("builtins.input", confirm)
    cli.maintain(spec, subject or SUBJECTS[spec.platform])


def bind(directory, owner):
    directory.command(str(uuid4()), {"action": "bind", "accountId": owner, "generation": 0, "revision": 1,
                                     "grantId": next(iter(directory._grants()))}, {})


@pytest.mark.parametrize("platform", SUBJECTS)
def test_preview_prepare_and_revoke(local, platform, monkeypatch, capsys):
    owner = create(local, platform)
    target = local.root / cli.CATALOGUE
    spec = args(local, owner, "prepare", until=FUTURE, apply=False)
    run(monkeypatch, spec)
    assert not target.exists() and not (local.root / cli.LOCK).exists()
    spec.apply = True
    run(monkeypatch, spec)
    assert not local.get(owner)["bound"]
    bind(local, owner)
    expected = {"identity"} if platform == "douyin" else {"identity", "login"}
    assert set(local.binding_status(owner, 1)["actions"]) == expected
    if platform == "douyin":
        assert local.binding_status(owner, 1, external=True)["actions"] == []
        with pytest.raises(HTTPException):
            local.require_live_binding(platform, owner, 1, "publish")
    run(monkeypatch, args(local, owner, "add", "collect", FUTURE - 1))
    assert local.resolve(owner, 1, "collect").subject == SUBJECTS[platform]
    run(monkeypatch, args(local, owner, "remove", "collect"))
    with pytest.raises(HTTPException):
        local.resolve(owner, 1, "collect")
    assert SUBJECTS[platform] not in capsys.readouterr().out


def test_wechat_deadline_and_replay(local, monkeypatch):
    owner = create(local)
    command = str(uuid4())
    subject = SUBJECTS["wechat-oa"]
    bound = local.provision_wechat_binding(command, owner, subject)
    run(monkeypatch, args(local, owner, "add", "collect", FUTURE))
    status = local.binding_status(owner, 1, explain=True)
    assert status["actionExpires"] == {"collect": FUTURE} and status["expires"] > FUTURE
    assert local.resolve(owner, 1, "browser_draft").subject == subject
    assert local.provision_wechat_binding(command, owner, subject) == bound
    local.provision_wechat_binding(str(uuid4()), owner, subject)
    assert local.resolve(owner, 2, "collect").subject == subject
    monkeypatch.setattr(time, "time", lambda: FUTURE)
    with pytest.raises(HTTPException):
        local.resolve(owner, 2, "collect")
    assert local.resolve(owner, 2, "browser_draft").subject == subject
    assert local.binding_status(owner, 2, explain=True)["actionExpires"] == {"collect": FUTURE}


@pytest.fixture
def rebound(local):
    owner = create(local)
    subject = SUBJECTS["wechat-oa"]
    old = {"platform": "wechat-oa", "subject": subject, "mode": "authentication",
           "actions": ["identity", "credentials", "browser_draft"], "expires": FUTURE}
    (local.root / cli.CATALOGUE).write_text(json.dumps({"legacy": old}))
    bind(local, owner)
    reference = local.resolve(owner, 1, "identity").credential_reference
    reference.write_text(json.dumps({"grantId": "legacy", "mode": "authentication"}))
    for _ in range(2):
        local.command(str(uuid4()), {"action": "identity", "accountId": owner, "generation": 1, "revision": 2}, {})
    local.provision_wechat_binding(str(uuid4()), owner, subject)
    return owner, reference


@pytest.mark.parametrize("legacy_collect", [False, True])
def test_rebound_only_changes_current_grant(local, rebound, monkeypatch, legacy_collect):
    owner, reference = rebound
    original = local._grants()
    if legacy_collect:
        original["legacy"]["actions"].append("collect")
        (local.root / cli.CATALOGUE).write_text(json.dumps(original))
        for generation in (1, 2):
            with pytest.raises(HTTPException):
                local.resolve(owner, generation, "collect")
    current, = original.keys() - {"legacy"}
    prior_reference = reference.read_bytes()
    spec = args(local, owner, "add", "collect", FUTURE, apply=False)
    run(monkeypatch, spec)
    assert local._grants() == original
    spec.apply = True
    run(monkeypatch, spec)
    assert local._grants() == {**original, current: {
        **original[current], "actions": ["identity", "login", "browser_draft", "collect"],
        "actionExpires": {"collect": FUTURE},
    }}
    assert local.resolve(owner, 2, "collect").generation == 2
    with pytest.raises(HTTPException):
        local.resolve(owner, 1, "collect")
    with pytest.raises(HTTPException):
        local.resolve(owner, 2, "credentials")
    with pytest.raises(cli.Blocked, match="已生效"):
        run(monkeypatch, spec)
    run(monkeypatch, args(local, owner, "remove", "collect"))
    assert local._grants() == original
    assert reference.read_bytes() == prior_reference


def test_rebound_checks_previous_reference_again_after_confirmation(local, rebound, monkeypatch):
    owner, reference = rebound
    original = local._grants()
    with pytest.raises(cli.Blocked, match="历史绑定"):
        run(monkeypatch, args(local, owner, "add", "collect", FUTURE), callback=lambda: reference.write_text("{}"))
    assert local._grants() == original


@pytest.mark.parametrize("change", ["event", "receipt", "reference", "owner", "unknown", "unbound", "generation",
                                    "occupied", "subject"])
def test_rebound_requires_proven_history(local, rebound, monkeypatch, change):
    owner, reference = rebound
    path = local.root / cli.CATALOGUE
    if change == "event":
        with local.db() as db:
            db.execute("DELETE FROM event WHERE action='bind' AND generation=1")
    elif change == "receipt":
        with local.db() as db:
            db.execute("""UPDATE command SET response=json_set(response, '$.subject', 'gh_other')
                          WHERE json_extract(response, '$.bindingGeneration')=1
                          AND json_type(response, '$.verificationMode') IS NULL""")
    elif change == "occupied":
        other = create(local)
        with local.db() as db:
            db.execute("UPDATE account SET grant_id='legacy',subject=? WHERE id=?", (SUBJECTS["wechat-oa"], other))
    elif change == "subject":
        with local.db() as db:
            db.execute("UPDATE account SET subject='gh_other' WHERE id=?", (owner,))
    elif change == "reference":
        reference.write_text(json.dumps({**json.loads(reference.read_text()), "generation": 2}))
    elif change in ("owner", "unknown"):
        grants = local._grants()
        if change == "owner":
            grants["legacy"]["preparedForAccount"] = create(local)
        else:
            grants["unproven"] = grants["legacy"]
        path.write_text(json.dumps(grants))
    elif change == "unbound":
        local.command(str(uuid4()), {"action": "unbind", "accountId": owner, "generation": 2, "revision": 3}, {})
    spec = args(local, owner, "pause") if change == "unbound" else args(local, owner, "add", "collect", FUTURE)
    if change == "generation":
        spec.generation = 1
    original = path.read_bytes()
    with pytest.raises(cli.Blocked):
        run(monkeypatch, spec)
    assert path.read_bytes() == original


def test_expired_mixed_grant_requires_reverification(local, monkeypatch, capsys):
    owner = create(local)
    old = ["identity", "login", "collect", "browser_draft", "draft_create", "credentials", "publish", "reply"]
    original = {"platform": "wechat-oa", "mode": "authentication", "actions": old, "expires": FUTURE,
                "subject": SUBJECTS["wechat-oa"]}
    path = local.root / cli.CATALOGUE
    path.write_text(json.dumps({"private": original}))
    bind(local, owner)
    path.write_text(json.dumps({"private": {**original, "expires": 1}}))
    run(monkeypatch, args(local, owner, "refresh", "collect", FUTURE))
    grant = local._grants()["private"]
    assert grant["expiredAccessHistory"][0]["actions"] == old
    assert grant["actions"] == ["identity", "login", "collect"]
    with pytest.raises(HTTPException):
        local.resolve(owner, 1, "collect")
    assert local.binding_status(owner, 1, explain=True)["identityPending"]
    with account_auth.binding_scope(local.resolve(owner, 1, "identity")):
        attempt = account_auth.begin_identity_check()
        account_auth.confirm_subject("wechat-oa", original["subject"], attempt)
    assert not local.binding_status(owner, 1, explain=True).get("identityPending")
    assert local.resolve(owner, 1, "collect").subject == original["subject"]
    for action in old[3:]:
        with pytest.raises(HTTPException):
            local.resolve(owner, 1, action)
    run(monkeypatch, args(local, owner, "add", "browser_draft_read", FUTURE - 10))
    assert local.resolve(owner, 1, "browser_draft_read")
    with pytest.raises(HTTPException):
        local.resolve(owner, 1, "browser_draft")
    run(monkeypatch, args(local, owner, "pause"))
    assert local.binding_status(owner, 1)["state"] == "expired"
    run(monkeypatch, args(local, owner, "refresh", until=FUTURE))
    assert local.binding_status(owner, 1)["actions"] == ["identity", "login"]
    assert original["subject"] not in capsys.readouterr().out


def test_mismatch_and_race(local, monkeypatch):
    owner = create(local, "twitter-x")
    run(monkeypatch, args(local, owner, "prepare", until=FUTURE))
    bind(local, owner)
    path = local.root / cli.CATALOGUE
    original = path.read_bytes()
    spec = args(local, owner, "add", "collect", FUTURE)
    with pytest.raises(cli.Blocked):
        run(monkeypatch, spec, "@other")
    with pytest.raises(cli.Blocked):
        run(monkeypatch, args(local, create(local, "twitter-x"), "prepare", until=FUTURE), "abc_def")
    with pytest.raises(cli.Blocked):
        run(monkeypatch, args(local, owner, "add", "collect", FUTURE + 1))
    with pytest.raises(cli.Blocked):
        run(monkeypatch, args(local, owner, "add", "browser_draft_read", FUTURE))
    assert path.read_bytes() == original
    other = {**local._grants(), "other": {"untouched": True}}
    with pytest.raises(cli.Blocked):
        run(monkeypatch, spec, callback=lambda: path.write_text(json.dumps(other)))
    assert local._grants() == other


def test_scope_and_toutiao(local, monkeypatch):
    owner = create(local, "toutiao")
    spec = args(local, owner, "prepare", until=FUTURE)
    with pytest.raises(cli.Blocked, match="人工"):
        run(monkeypatch, spec, "test1")
    spec.scope = "simulation"
    with pytest.raises(cli.Blocked, match="范围"):
        run(monkeypatch, spec, "test1")
    monkeypatch.setenv("SUPERMARKETING_RUN_FIXTURES", "1")
    run(monkeypatch, spec, "test1")
    bind(local, owner)
    assert local.binding_status(owner, 1)["actions"] == ["identity"]
    monkeypatch.delenv("SUPERMARKETING_RUN_FIXTURES")
    with pytest.raises(cli.Blocked):
        run(monkeypatch, args(local, owner, "add", "collect", FUTURE), "test1")


@pytest.mark.parametrize("deadline", [True, None, "2099", FUTURE + 1, float("nan"), {}, []])
def test_invalid_read_deadline_does_not_disable_writing(deadline):
    grant = dict(platform="douyin", mode="authentication", actions=["publish", "collect", "identity"],
                 subject="1234", expires=FUTURE, actionExpires={"collect": deadline})
    assert AccountDirectory._grant_status(grant, "douyin", time.time())[1] == ["identity"]
    grant.update(platform="wechat-oa", subject="gh_fixture", actions=["browser_draft", "collect", "identity"])
    assert AccountDirectory._grant_status(grant, "wechat-oa", time.time())[1] == ["browser_draft", "identity"]


def test_prepared_identity_cannot_be_taken_by_another_account(local, monkeypatch):
    owner, other = create(local), create(local)
    run(monkeypatch, args(local, owner, "prepare", until=FUTURE))
    assert not local.options("wechat-oa")
    assert not local.binding_status(other, 0)["grants"]
    assert len(local.binding_status(owner, 0)["grants"]) == 1
    with pytest.raises(HTTPException, match="指定"):
        bind(local, other)
    bind(local, owner)
    assert local.get(owner)["bound"]


def test_refuse_wrong_scope_reference_and_redirected_files(local, monkeypatch):
    owner = create(local)
    local.provision_wechat_binding(str(uuid4()), owner, SUBJECTS["wechat-oa"])
    path = local.root / cli.CATALOGUE
    original = path.read_bytes()
    spec = args(local, owner, "add", "collect", FUTURE)
    spec.operations = local.root.parent
    with pytest.raises(cli.Blocked):
        run(monkeypatch, spec)
    spec.operations = local.root
    reference = local.resolve(owner, 1, "identity").credential_reference
    reference.write_text("{}")
    with pytest.raises(ValueError):
        run(monkeypatch, spec)
    assert path.read_bytes() == original
    moved = path.rename(path.with_suffix(".moved"))
    path.symlink_to(moved)
    with pytest.raises(cli.Blocked):
        run(monkeypatch, spec)
    assert moved.read_bytes() == original


def test_cancel_and_reject_unknown_action(local, monkeypatch, capsys):
    owner = create(local)
    spec = args(local, owner, "prepare", until=FUTURE)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    with pytest.raises(cli.Blocked, match="取消"):
        cli.maintain(spec, SUBJECTS["wechat-oa"])
    assert not (local.root / cli.CATALOGUE).exists()
    with pytest.raises(cli.Blocked):
        args(local, owner, "add", "publish", FUTURE)
    assert cli.main(["prepare", "--subject", "do-not-print"]) == 1
    assert "do-not-print" not in capsys.readouterr().err
