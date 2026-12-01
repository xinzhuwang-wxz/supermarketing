import json
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from supermarketing.account_matrix import snapshot
from supermarketing.account_packages import AccountPackages, EMPTY
from supermarketing.manual_publish import build_package
from supermarketing.operating_accounts import AccountDirectory


def test_account_package_and_reviewed_handoff(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path / "ledger"))
    directory = AccountDirectory(tmp_path)
    accounts = AccountPackages(directory)
    create = {"action": "create", "platform": "bilibili", "displayName": "Demo Studio"}
    operating_account = directory.command("create-demo", create, {"bilibili"})
    assert directory.command("create-demo", create, {"bilibili"}) == operating_account
    with pytest.raises(HTTPException) as conflict:
        directory.command("create-demo", {**create, "displayName": "Different"}, {"bilibili"})
    assert conflict.value.status_code == 409

    account_id = operating_account["accountId"]
    original = accounts.inspect(account_id)
    candidate_body = {
        "action": "candidate",
        "revision": original["revision"],
        "parent": original["active"],
        "fields": {**EMPTY, "audience": "First-time learners"},
    }
    candidate = accounts.write(account_id, "save-demo", candidate_body)
    assert accounts.write(account_id, "save-demo", candidate_body) == candidate
    assert accounts.pin(account_id)["version"] == original["active"]

    restored = AccountPackages(AccountDirectory(tmp_path))
    restored.write(account_id, "activate-demo", {
        "action": "activate",
        "revision": restored.inspect(account_id)["revision"],
        "parent": original["active"],
        "version": candidate["version"],
    })
    assert restored.pin(account_id)["fields"]["audience"] == "First-time learners"
    assert restored.pin(account_id, original["active"])["fields"]["audience"] == ""
    assert snapshot(directory)["total"] == 1

    outputs = tmp_path / "outputs"
    with pytest.raises(ValueError, match="审核"):
        build_package(outputs, "bilibili", "Demo", "Sample", "", [], False, account_id=account_id)
    assert not outputs.exists()
    zip_path = build_package(outputs, "bilibili", "Demo", "Sample", "", [], True, account_id=account_id)
    with ZipFile(zip_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert archive.read("body.txt") == b"Sample"
    assert manifest["accountId"] == account_id
    assert manifest["status"] == "ready_for_manual_submission"


def test_wechat_preview_escapes_active_html_and_remote_media(tmp_path):
    zip_path = build_package(
        tmp_path, "wechat-oa", "<Example>",
        '<script>alert(1)</script>\n\n![remote](https://example.invalid/p.png)', "", [], True,
    )
    with ZipFile(zip_path) as archive:
        article = archive.read("article.html").decode()
    assert "&lt;Example&gt;" in article
    assert "<script>" not in article
    assert "<img" not in article
