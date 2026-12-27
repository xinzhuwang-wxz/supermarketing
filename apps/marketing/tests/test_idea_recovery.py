"""Offline common-watermark recovery of topics, receipts and interrupted removals."""
import json
from pathlib import Path
from uuid import uuid4

import pytest

from easel.idea_records import IdeaError, IdeaRecords
from easel.marketing_signals import signal_database
from easel.recovery import reconciliation, restore, snapshot, verify_archive
from easel.recovery_fence import CONTROL


def key():
    return str(uuid4())


def allow(*args):
    pass


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "skills/shared/scripts"))
    import calendar_ops

    for name in ("RECOVERY_JOURNAL", "DSH_SESSION_DIR", "DSH_ATTACHMENT_DIR", "RESTORE_ANCHOR_SHA256"):
        monkeypatch.delenv("SUPERMARKETING_" + name, raising=False)
    root = tmp_path / "source"
    (root / "dsh/sessions").mkdir(parents=True)
    (root / "operations").mkdir()
    (root / "outputs").mkdir()
    archive = tmp_path / "archive"

    def ledger(base):
        return IdeaRecords(base / "outputs/_ideas.json", base / "operations", calendar_ops)

    def cut(seal=False):
        return snapshot(archive, root, root / "operations", seal=seal, outputs=root / "outputs")

    return ledger(root), cut, archive, ledger


def test_rollback_preserves_deleted_receipts_and_campaign_without_copying_later_content(workspace, tmp_path):
    src, cut, archive, ledger = workspace
    create, edit, delete, later, update = [key() for _ in range(5)]
    subject = {"title": "同名", "accountId": "A"}
    keep = src.create(subject, key(), 3, allow)
    row = src.create(subject, create, 3, allow)
    with signal_database(src.operations) as db:
        db.execute("INSERT INTO campaign(id,idea) VALUES('private',?)", (row["id"],))
    cut()
    src.edit(row["id"], {"note": "后续私密内容"}, 1, 3, edit, allow)
    src.delete(row["id"], 2, 3, delete, allow)
    src.create(subject, later, 3, allow)
    src.edit(keep["id"], {"title": "后续版本"}, 1, 3, update, allow)
    cut(seal=True)

    def objects():
        return {p: p.read_bytes() for p in archive.rglob("*") if p.is_file()}

    before = objects()
    checked = verify_archive(archive, through=1)
    expected = {"removed": 1, "retiredRequests": 3, "reservedRequests": 2}
    assert checked["ideaProjection"] == expected
    for name in ("target", "retry"):
        target = tmp_path / name
        result = restore(archive, target, through=1, expected_cut_sha256=checked["cutSha256"])
        assert result["dispatchFrozen"] and result["ideaProjection"] == expected
        restored = ledger(target)
        assert restored.read() == [keep]
        for req in (create, edit, delete, later, update):
            state = "deleted" if req in (create, edit, delete) else "incomplete"
            receipt = restored.lookup(req, "A", 3)
            assert receipt["state"] == state
            assert bool(receipt.get("outsideCut")) == (req in (later, update))
            with pytest.raises(IdeaError):
                restored.create(subject, req, 3, allow)
            with pytest.raises(IdeaError):
                restored.lookup(req, "A", 4)
        with signal_database(restored.operations) as db:
            assert tuple(db.execute("SELECT * FROM campaign_owner").fetchone()) == ("private", "A")
        assert "后续私密内容".encode() not in (restored.operations / "signals.sqlite3").read_bytes()
        assert reconciliation(target, check_only=True)["dispatchFrozen"]
    assert objects() == before
    assert not reconciliation(target, release=True)["dispatchFrozen"]
    assert not reconciliation(target, release=True)["dispatchFrozen"]
    assert ledger(target).read() == [keep]


def test_interrupted_retirement_and_old_format_do_not_erase_a_present_object(workspace, tmp_path, monkeypatch):
    src, cut, archive, ledger = workspace
    create, delete = key(), key()
    row = src.create({"title": "原选题"}, create, None, allow)
    cut()

    def fail(*_):
        raise OSError("before replacement")

    with monkeypatch.context() as patch:
        patch.setattr(src.storage, "atomic_write", fail)
        with pytest.raises(OSError):
            src.delete(row["id"], 1, None, delete, allow)
    cut()
    target = tmp_path / "interrupted"
    restore(archive, target, through=1)
    restored = ledger(target)
    assert restored.read() == [row]
    assert restored.lookup(create, "", None)["state"] == "applied"
    assert restored.lookup(delete, "", None)["state"] == "incomplete"
    src.delete(row["id"], 1, None, delete, allow)
    with signal_database(src.operations) as db:
        db.execute("DROP TABLE retired_idea_record")
    cut(seal=True)
    for check in ({"check_only": True}, {"release": True}):
        with pytest.raises(ValueError, match="重新恢复"):
            reconciliation(target, **check)
    assert (restored.operations / CONTROL / "hold.json").is_file()
    fresh = tmp_path / "fresh"
    restore(archive, fresh, through=1)
    assert ledger(fresh).read() == []
    assert ledger(fresh).lookup(delete, "", None)["state"] == "deleted"


def test_legacy_topic_without_request_keys_needs_positive_retirement_evidence(workspace, tmp_path):
    src, cut, archive, ledger = workspace
    src.path.write_text(json.dumps([{"id": "old", "title": "old"}]))
    cut()
    src.path.write_text("[]")
    cut()
    target = tmp_path / "target"
    with pytest.raises(ValueError, match="退役证据不足"):
        restore(archive, target, through=1)
    assert not target.exists()
    src.path.write_text(json.dumps([{"id": "old", "title": "old"}]))
    src.delete("old", 1, None, None, allow)
    cut(seal=True)
    restore(archive, target, through=1)
    assert ledger(target).read() == []


@pytest.mark.parametrize("name", ["operations/signals.sqlite3", "outputs/_ideas.json"])
def test_damaged_later_evidence_never_publishes_a_partial_target(workspace, tmp_path, name):
    src, cut, archive, _ = workspace
    row = src.create({"title": "旧"}, key(), None, allow)
    cut()
    src.delete(row["id"], 1, None, key(), allow)
    final = cut(seal=True)
    (archive / "objects" / final["put"][name]).write_bytes(b"damaged")
    target = tmp_path / "target"
    with pytest.raises(ValueError, match="摘要不符"):
        restore(archive, target, through=1)
    assert not target.exists()


def test_repeated_rollback_before_the_first_topic_keeps_writes_reserved(workspace, tmp_path):
    src, cut, archive, ledger = workspace
    cut()
    later, deleted, delete = key(), key(), key()
    src.create({"title": "新对象"}, later, None, allow)
    gone = src.create({"title": "删后"}, deleted, None, allow)
    src.delete(gone["id"], 1, None, delete, allow)
    cut(seal=True)
    first = tmp_path / "first"
    restore(archive, first, through=1)
    assert not reconciliation(first, release=True)["dispatchFrozen"]
    snapshot(archive, first, first / "operations", seal=True)
    second = tmp_path / "second"
    restore(archive, second, through=1)
    result = ledger(second)
    assert result.read() == []
    assert result.lookup(later, "", None)["state"] == "incomplete"
    assert result.lookup(delete, "", None)["state"] == "deleted"
    assert result.lookup(deleted, "", None)["state"] == "deleted"
    for item in (later, deleted, delete):
        with pytest.raises(IdeaError):
            result.create({"title": "新对象"}, item, None, allow)


def test_unconfigured_legacy_workspace_keeps_json_only_storage(workspace):
    src, _, _, _ = workspace
    row = src.create({"title": "旧版选题"}, None, None, allow)
    src.delete(row["id"], 1, None, None, allow)
    assert src.read() == []
    assert not (src.operations / "signals.sqlite3").exists()
