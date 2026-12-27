"""Publication retries retain one remote submission and independent local state."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from easel import publish_operations
from easel.publish_operations import OperationConflict, OperationStateError, PublishOperations


def test_idempotency_key_survives_restart_and_rejects_different_payload(tmp_path):
    store = PublishOperations(tmp_path)
    original, created = store.create("bilibili", {"title": "first", "media": ["a.mp4"]}, "request-one")
    repeated, repeated_created = PublishOperations(tmp_path).create(
        "bilibili", {"media": ["a.mp4"], "title": "first"}, "request-one")
    assert created and not repeated_created
    assert repeated == original
    with pytest.raises(OperationConflict):
        store.create("bilibili", {"title": "different"}, "request-one")
    assert store.get(original["operation_id"])["payload"]["title"] == "first"


def test_concurrent_creation_claims_only_one_operation(tmp_path):
    def create(_):
        return PublishOperations(tmp_path).create("toutiao", {"title": "same"}, "shared")

    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(create, range(16)))
    assert sum(created for _, created in results) == 1
    assert len({record["operation_id"] for record, _ in results}) == 1


def test_same_platform_operations_and_sms_files_are_independent(tmp_path):
    store = PublishOperations(tmp_path)
    first, _ = store.create("bilibili", {"title": "one"}, "one")
    second, _ = store.create("bilibili", {"title": "two"}, "two")
    first_paths = store.paths(first["operation_id"])
    second_paths = store.paths(second["operation_id"])
    first_paths["code"].write_text("123456")
    second_paths["code"].write_text("654321")
    first_paths["status"].write_text('{"state":"sms_required"}')
    second_paths["status"].write_text('{"state":"starting"}')
    assert first_paths["code"].read_text() == "123456"
    assert second_paths["code"].read_text() == "654321"
    assert json.loads(first_paths["status"].read_text())["state"] == "sms_required"
    with store.execution(first["operation_id"]) as claimed:
        assert claimed
        assert store.get(first["operation_id"])["state"] == "submitting"
        assert store.get(second["operation_id"])["state"] == "prepared"


def test_unknown_response_is_not_submitted_again(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("toutiao", {"title": "published but response lost"}, "lost")
    operation_id = record["operation_id"]
    remote_calls = []
    with store.execution(operation_id) as claimed:
        assert claimed
        remote_calls.append(operation_id)
        store.mark_unknown(operation_id, "response lost")
    repeated, created = PublishOperations(tmp_path).create("toutiao", record["payload"], "lost")
    assert not created
    assert repeated["state"] == "unknown"
    with PublishOperations(tmp_path).execution(operation_id) as claimed:
        assert not claimed
    assert remote_calls == [operation_id]


def test_process_exit_during_submission_becomes_unknown(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("toutiao", {"title": "interrupted"}, "crash")
    operation_id = record["operation_id"]
    script = """
import os, sys
from pathlib import Path
from easel.publish_operations import PublishOperations
with PublishOperations(Path(sys.argv[1])).execution(sys.argv[2]) as claimed:
    assert claimed
    os._exit(23)
"""
    app_root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), operation_id],
                            env={**os.environ, "PYTHONPATH": str(app_root)}, check=False)
    assert result.returncode == 23
    resumed = PublishOperations(tmp_path)
    assert resumed.get(operation_id)["state"] == "unknown"
    with resumed.execution(operation_id) as claimed:
        assert not claimed


def test_matching_intents_does_not_recover_or_rewrite_operations(tmp_path):
    store = PublishOperations(tmp_path)
    prefix = "manuscript-draft-original-"
    waiting, _ = store.create("wechat-oa", {"draft": True}, prefix + "waiting")
    waiting_id = waiting["operation_id"]
    waiting_path = tmp_path / "operations" / waiting_id / "operation.json"
    # Model a runner whose subprocess died before persisting its outcome.
    store._save({**waiting, "state": "submitting"})
    done, _ = store.create("wechat-oa", {"draft": True}, prefix + "done")
    with store.execution(done["operation_id"]) as claimed:
        assert claimed
        store.remote_succeeded(done["operation_id"], {
            "draft": True, "media_id": "sample-verified-draft", "success": True,
        })
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = store.matching_intents("wechat-oa", prefix)
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after
    by_id = {row["operation_id"]: row for row in result}
    assert by_id[waiting_id]["state"] == "submitting"
    assert by_id[done["operation_id"]]["receipt"]["media_id"] == "sample-verified-draft"
    assert store.get(waiting_id, recover_interrupted=False)["state"] == "submitting"
    assert waiting_path.read_bytes() == before[waiting_path]
    # The deliberate recovery action still detects abandonment and prevents replay.
    assert store.get(waiting_id)["state"] == "unknown"


def test_concurrent_execution_is_not_claimed(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("toutiao", {}, "concurrent")
    with store.execution(record["operation_id"]) as claimed:
        assert claimed
        with PublishOperations(tmp_path).execution(record["operation_id"]) as second:
            assert not second
        store.mark_failed(record["operation_id"], "rejected before submission")
    assert store.get(record["operation_id"])["state"] == "failed"


def test_local_failure_retries_receipt_only_and_skips_completed_callback(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "record-failure")
    operation_id = record["operation_id"]
    receipt = {"url": "https://example.invalid/video/1", "remote_id": "1"}
    with store.execution(operation_id) as claimed:
        assert claimed
        store.remote_succeeded(operation_id, receipt)
    failed = store.record_local(operation_id, lambda *_: False)
    assert failed["state"] == "remote_succeeded"
    assert failed["local_record_state"] == "failed"
    assert failed["receipt"] == receipt
    calls = []
    success = PublishOperations(tmp_path).record_local(operation_id, lambda *args: calls.append(args))
    assert success["state"] == "success"
    assert success["local_record_state"] == "complete"
    store.record_local(operation_id, lambda *_: pytest.fail("recorded twice"))
    assert calls == [(operation_id, receipt)]
    with store.execution(operation_id) as claimed:
        assert not claimed


def test_receipt_survives_primary_status_write_failure(tmp_path, monkeypatch):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "receipt-failure")
    operation_id = record["operation_id"]
    original_write = publish_operations.write_json
    receipt = {"remote_id": "durable"}
    with store.execution(operation_id):
        def reject_status(path, data):
            if path.name == "operation.json":
                raise OSError("status storage unavailable")
            original_write(path, data)
        monkeypatch.setattr(publish_operations, "write_json", reject_status)
        with pytest.raises(OSError, match="status storage"):
            store.remote_succeeded(operation_id, receipt)
        recovered = PublishOperations(tmp_path).get(operation_id)
        assert recovered["receipt"] == receipt
        assert recovered["state"] == "remote_succeeded"
        monkeypatch.setattr(publish_operations, "write_json", original_write)
    assert store.record_local(operation_id, lambda *_: True)["state"] == "success"


def test_atomic_save_failure_keeps_previous_file(tmp_path, monkeypatch):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "atomic")
    operation_id = record["operation_id"]
    path = tmp_path / "operations" / operation_id / "operation.json"
    previous = path.read_bytes()
    def reject_replace(*_):
        raise OSError("replacement rejected")
    monkeypatch.setattr(Path, "replace", reject_replace)
    with pytest.raises(OSError, match="replacement rejected"):
        with store.execution(operation_id):
            pytest.fail("runner must not start without durable submitting state")
    assert path.read_bytes() == previous
    assert not list(path.parent.glob("*.tmp"))


def test_local_upsert_survives_crash_between_callback_and_status(tmp_path, monkeypatch):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "local-upsert")
    operation_id = record["operation_id"]
    with store.execution(operation_id):
        store.remote_succeeded(operation_id, {"remote_id": "1"})
    calendar = {}
    def upsert(key, receipt):
        calendar[key] = receipt
    original_write = publish_operations.write_json
    def reject_completed(path, data):
        if data.get("local_record_state") == "complete":
            raise OSError("final status failed")
        original_write(path, data)
    monkeypatch.setattr(publish_operations, "write_json", reject_completed)
    with pytest.raises(OSError):
        store.record_local(operation_id, upsert)
    monkeypatch.setattr(publish_operations, "write_json", original_write)
    assert store.record_local(operation_id, upsert)["state"] == "success"
    assert calendar == {operation_id: {"remote_id": "1"}}


def test_corrupt_record_and_invalid_paths_fail_without_reset(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "corrupt")
    path = tmp_path / "operations" / record["operation_id"] / "operation.json"
    path.write_text("{broken")
    with pytest.raises(Exception, match="损坏"):
        store.create("bilibili", {}, "corrupt")
    assert path.read_text() == "{broken"
    with pytest.raises(ValueError, match="Invalid publication"):
        store.get("../../escape")


def test_cannot_record_unconfirmed_remote_success(tmp_path):
    store = PublishOperations(tmp_path)
    record, _ = store.create("bilibili", {}, "not-submitted")
    with pytest.raises(OperationStateError):
        store.record_local(record["operation_id"], lambda *_: True)
