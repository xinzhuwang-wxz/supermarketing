"""Live WeChat draft reconciliation uses independent evidence of the original effect."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor
import json
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from easel.operating_accounts import AccountDirectory
from easel.postgres_draft_handoff import HandoffPending
from easel.publish_operations import OperationConflict
from easel.scheduled_effects import ScheduleStore, encode, stamp


@pytest.fixture
def original_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    monkeypatch.delenv("SUPERMARKETING_RUN_FIXTURES", raising=False)
    monkeypatch.delenv("SUPERMARKETING_RECOVERY_JOURNAL", raising=False)
    directory = AccountDirectory(tmp_path)
    monkeypatch.setattr(directory, "get", lambda _account: {"platform": "wechat-oa"})
    store = ScheduleStore(directory)
    clock = datetime.now(timezone.utc)
    descriptor = {
        "requestId": "original-request",
        "accountId": "account",
        "generation": 1,
        "subject": "original-subject",
        "action": "draft",
        "mode": "live",
        "versionId": "version",
        "workId": "work",
        "reviewId": "review",
        "files": [{"sha256": "reviewed-file"}],
        "platform": "wechat-oa",
        "draftContentSha256": sha256(b"reviewed draft").hexdigest(),
    }
    operation, _ = store.ops.create("wechat-oa", descriptor, descriptor["requestId"])
    operation_id = operation["operation_id"]
    with store.ops.execution(operation_id) as claimed:
        assert claimed
        store.ops.mark_unknown(
            operation_id,
            "Draft submission has no verified receipt",
            publication_observation={
                "requestId": descriptor["requestId"],
                "channelReceiptId": "original-media",
                "observedAt": stamp(clock - timedelta(seconds=10)),
            },
        )
    with store.db() as db:
        db.execute(
            """INSERT INTO entry
                (id,account,work,platform,subject,operation,state,descriptor)
                VALUES ('schedule','account','work','wechat-oa','original-subject',
                    ?,'unknown',?)""",
            (operation_id, encode(descriptor)),
        )

    def unexpected_channel_call(*args, **kwargs):
        pytest.fail("Live draft reconciliation must not call the offline channel")

    monkeypatch.setattr(type(store.channel), "send", unexpected_channel_call)
    monkeypatch.setattr(type(store.channel), "read", unexpected_channel_call)
    monkeypatch.setattr(type(store.channel), "callback", unexpected_channel_call)
    proof = {
        "mediaId": "original-media",
        "subject": descriptor["subject"],
        "bindingGeneration": descriptor["generation"],
        "contentSha256": descriptor["draftContentSha256"],
        "observedAt": stamp(clock - timedelta(seconds=5)),
    }
    return directory, operation_id, descriptor, proof


def test_live_draft_readback_recovers_original_operation_once(original_draft):
    directory, operation_id, descriptor, proof = original_draft
    reads = []

    def read_draft(entry_descriptor, media_id):
        reads.append((entry_descriptor, media_id))
        return proof

    store = ScheduleStore(directory, draft_reader=read_draft)
    with pytest.raises(HTTPException) as wrong_account:
        store.reconcile("schedule", "another-account")
    assert wrong_account.value.status_code == 403
    assert store.tick("schedule", "account")["state"] == "unknown"
    assert reads == []

    result = store.reconcile("schedule", "account")
    assert result["state"] == "draft"
    assert not result["writeBarrier"]
    assert result["receipt"]["operationId"] == operation_id
    assert result["receipt"]["channelReceiptId"] == proof["mediaId"]
    assert result["receipt"]["readbackVerified"] is True
    assert result["receipt"]["effect"] == "draft"
    assert result["callbacks"] == []
    assert result["billing"]["bill"] is None
    assert result["billing"]["actual"] is None

    restarted = ScheduleStore(directory, draft_reader=read_draft)
    repeated = restarted.reconcile("schedule", "account")
    assert repeated["receipt"] == result["receipt"]
    assert len(reads) == 1
    assert reads[0][1] == proof["mediaId"]
    for field in (
        "requestId",
        "accountId",
        "subject",
        "generation",
        "draftContentSha256",
    ):
        assert reads[0][0][field] == descriptor[field]
    assert store.ops.get(operation_id)["state"] == "success"
    with restarted.db() as db:
        assert db.execute("SELECT count(*) FROM effect").fetchone()[0] == 1
        assert (
            db.execute(
                "SELECT count(*) FROM charge_obligation WHERE bill IS NOT NULL"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("keep_local_acknowledgement", [True, False])
def test_shared_commit_uncertainty_keeps_barrier_until_original_receipt_is_read(
    original_draft, keep_local_acknowledgement
):
    directory, operation_id, descriptor, proof = original_draft
    handoff = Mock()
    handoff.result.return_value = None
    handoff.acknowledgement.return_value = None
    handoff.fee_quote.return_value = None
    handoff.claim_read.return_value = 2
    handoff.settle.side_effect = HandoffPending()
    provider = Mock(return_value=proof)
    store = ScheduleStore(directory, draft_reader=provider, draft_handoff=handoff)

    pending = store.reconcile("schedule", "account")
    assert pending["state"] == "unknown" and pending["writeBarrier"]
    assert pending["receipt"] is None and pending["billing"]["bill"] is None
    expected_scope = {**descriptor, "operationId": operation_id}
    handoff.claim_read.assert_called_once_with(expected_scope)
    sent_to_shared_scope, shared_receipt, generation = handoff.settle.call_args.args
    assert (sent_to_shared_scope, generation) == (expected_scope, 2)
    assert store.ops.get(operation_id)["state"] == "unknown"
    if not keep_local_acknowledgement:
        operation_file = store.root / "operations" / operation_id / "operation.json"
        at_restore_cut = json.loads(operation_file.read_text())
        del at_restore_cut["publicationObservation"]
        operation_file.write_text(json.dumps(at_restore_cut))

    handoff.result.return_value = shared_receipt
    restarted = ScheduleStore(directory, draft_reader=provider, draft_handoff=handoff)
    completed = restarted.reconcile("schedule", "account")
    assert completed["state"] == "draft" and not completed["writeBarrier"]
    assert completed["receipt"] == shared_receipt
    assert completed["billing"]["actual"] is None and completed["billing"]["bill"] is None
    provider.assert_called_once_with(descriptor, proof["mediaId"])
    handoff.settle.assert_called_once()


@pytest.mark.parametrize("local_conflicts", [False, True])
def test_shared_acknowledgement_allows_only_original_readback(original_draft, local_conflicts):
    directory, operation_id, descriptor, proof = original_draft
    handoff = Mock()
    handoff.result.return_value = None
    handoff.claim_read.return_value = 2
    handoff.fee_quote.return_value = None
    provider = Mock(return_value=proof)
    store = ScheduleStore(directory, draft_reader=provider, draft_handoff=handoff)
    observation = store.ops.get(operation_id)["publicationObservation"]
    if local_conflicts:
        handoff.acknowledgement.return_value = {**observation, "channelReceiptId": "different-media"}
    else:
        handoff.acknowledgement.return_value = observation
        operation_file = store.root / "operations" / operation_id / "operation.json"
        at_restore_cut = json.loads(operation_file.read_text())
        del at_restore_cut["publicationObservation"]
        operation_file.write_text(json.dumps(at_restore_cut))

    result = store.reconcile("schedule", "account")
    handoff.acknowledgement.assert_called_once_with({**descriptor, "operationId": operation_id})
    if local_conflicts:
        assert result["state"] == "unknown" and result["writeBarrier"]
        provider.assert_not_called()
        handoff.claim_read.assert_not_called()
    else:
        assert result["state"] == "draft" and result["receipt"]["channelReceiptId"] == observation["channelReceiptId"]
        provider.assert_called_once_with(descriptor, observation["channelReceiptId"])


@pytest.mark.parametrize("already_billed", [False, True])
def test_shared_quote_only_replaces_an_unconfirmed_local_estimate(original_draft, already_billed):
    directory, operation, descriptor, proof = original_draft
    handoff = Mock()
    handoff.result.return_value = None
    handoff.acknowledgement.return_value = None
    handoff.claim_read.return_value = 2
    handoff.fee_quote.return_value = 23
    reader = Mock(return_value=proof)
    store = ScheduleStore(directory, draft_reader=reader, draft_handoff=handoff)
    status, actual, bill = ("observed", 27, "fixture-bill") if already_billed else ("unconfirmed", None, None)
    with store.db() as db:
        db.execute(
            "INSERT INTO charge_obligation VALUES(?,?,?,?,?,?)",
            (operation, descriptor["requestId"], 27, status, actual, bill),
        )
    result = store.reconcile("schedule", "account")
    if already_billed:
        assert result["state"] == "unknown" and result["billing"]["bill"] == bill
        assert result["billing"]["quote"] == result["billing"]["actual"] == 27
        reader.assert_not_called()
    else:
        assert result["state"] == "draft" and result["billing"]["quote"] == 23
        assert result["billing"]["bill"] is None and result["billing"]["actual"] is None
        reader.assert_called_once_with(descriptor, proof["mediaId"])


@pytest.mark.parametrize(("calendar_state", "fee"), [("scheduled", 23), ("missed", None)])
def test_older_calendar_projects_committed_send_without_resubmitting(original_draft, calendar_state, fee):
    directory, operation, descriptor, proof = original_draft
    handoff = Mock()
    handoff.suppression.return_value = None
    handoff.admitted.return_value = True
    handoff.fee_quote.return_value = fee
    handoff.result.return_value = None
    handoff.claim_read.return_value = 2
    reader = Mock(return_value=proof)
    writer = Mock()
    store = ScheduleStore(directory, draft_reader=reader, draft_writer=writer, draft_handoff=handoff)
    path = store.root / "operations" / operation / "operation.json"
    original = json.loads(path.read_text())
    handoff.acknowledgement.return_value = original.pop("publicationObservation")
    original["state"] = "prepared"
    path.write_text(json.dumps(original))
    with store.db() as db:
        db.execute("UPDATE entry SET state=? WHERE id='schedule'", (calendar_state,))

    with pytest.raises(HTTPException) as wrong_account:
        store.tick("schedule", "another-account")
    assert wrong_account.value.status_code == 403
    handoff.admitted.assert_not_called()
    if calendar_state == "scheduled":
        with pytest.raises(HTTPException) as cannot_withdraw:
            store.withdraw("schedule", "account")
        assert cannot_withdraw.value.status_code == 409
        handoff.admitted.side_effect = HandoffPending()
        with pytest.raises(HTTPException) as shared_unavailable:
            store.tick("schedule", "account")
        assert shared_unavailable.value.status_code == 503
        with store.db() as db:
            assert db.execute("SELECT state FROM entry WHERE id='schedule'").fetchone()[0] == "scheduled"
        assert store.ops.get(operation)["state"] == "prepared"
        handoff.admitted.side_effect = None
        handoff.admitted.reset_mock()
    pending = store.tick("schedule", "account")
    assert pending["operationId"] == operation and pending["state"] == "unknown" and pending["writeBarrier"]
    assert pending["receipt"] is None and pending["billing"]["actual"] is None
    if fee is not None:
        assert pending["billing"]["quote"] == fee and pending["billing"]["status"] == "unconfirmed"
    handoff.admitted.assert_called_once_with({**descriptor, "operationId": operation})
    writer.assert_not_called()
    reader.assert_not_called()

    result = store.reconcile("schedule", "account")
    assert result["state"] == "draft" and result["receipt"]["operationId"] == operation
    assert result["billing"]["bill"] is None
    if fee is not None:
        assert result["billing"]["quote"] == fee and result["billing"]["actual"] is None
    reader.assert_called_once_with(descriptor, proof["mediaId"])
    writer.assert_not_called()


@pytest.mark.parametrize("state", ["withdrawn", "superseded"])
def test_older_calendar_projects_shared_stop_without_creating_or_sending_work(original_draft, state):
    directory, operation, descriptor, _ = original_draft
    handoff = Mock()
    handoff.suppression.return_value = {
        "schedule": "schedule", "request": descriptor["requestId"], "operation": operation,
        "account": "account", "platform": "wechat-oa", "state": state,
    }
    writer = Mock()
    store = ScheduleStore(directory, draft_writer=writer, draft_handoff=handoff)
    original = store.tick("schedule", "account")
    assert original["state"] == state
    assert original["operationId"] == operation and original["receipt"] is None
    assert "replacementScheduleId" not in original
    handoff.admitted.assert_not_called()
    handoff.reserve.assert_not_called()
    writer.assert_not_called()


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        (None, None),
        ("mediaId", "another-media"),
        ("subject", "another-subject"),
        ("bindingGeneration", 2),
        ("bindingGeneration", True),
        ("contentSha256", "0" * 64),
        ("observedAt", "2000-01-01T00:00:00+00:00"),
        ("observedAt", "2000-01-01T00:00:00"),
    ],
    ids=[
        "missing",
        "media",
        "subject",
        "generation",
        "boolean-generation",
        "content",
        "stale",
        "naive-clock",
    ],
)
def test_live_draft_readback_requires_matching_evidence(
    original_draft, field, invalid_value
):
    directory, operation_id, _, proof = original_draft
    evidence = None if field is None else {**proof, field: invalid_value}
    store = ScheduleStore(directory, draft_reader=lambda *_: evidence)
    result = store.reconcile("schedule", "account")
    assert result["state"] == "unknown"
    assert result["writeBarrier"]
    assert result["receipt"] is None
    assert "receipt" not in store.ops.get(operation_id)
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM effect").fetchone()[0] == 0


def test_legacy_live_draft_receipt_metadata_does_not_establish_readback(original_draft):
    directory, operation_id, descriptor, proof = original_draft
    store = ScheduleStore(directory)
    store.ops.remote_succeeded(
        operation_id,
        {
            "operationId": operation_id,
            "requestId": descriptor["requestId"],
            "accountId": descriptor["accountId"],
            "versionId": descriptor["versionId"],
            "bindingGeneration": descriptor["generation"],
            "subject": descriptor["subject"],
            "workId": descriptor["workId"],
            "reviewId": descriptor["reviewId"],
            "platform": descriptor["platform"],
            "mode": "live",
            "effect": "draft",
            "filesSha256": sha256(encode(descriptor["files"]).encode()).hexdigest(),
            "channelReceiptId": proof["mediaId"],
            "readbackVerified": True,
            "observedAt": proof["observedAt"],
        },
    )
    result = store.reconcile("schedule", "account")
    assert result["writeBarrier"]
    assert result["receipt"] is None
    assert store.ops.get(operation_id)["state"] == "remote_succeeded"
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM effect").fetchone()[0] == 0


def test_acknowledgement_is_immutable_and_concurrent_readback_is_serial(original_draft):
    directory, operation_id, _, proof = original_draft
    calls = []

    def reader(_descriptor, draft_id):
        calls.append(draft_id)
        return proof

    store = ScheduleStore(directory, draft_reader=reader)
    original = store.ops.get(operation_id)["publicationObservation"]
    with pytest.raises(OperationConflict):
        store.ops.mark_unknown(operation_id, "same operation",
                               publication_observation={**original, "channelReceiptId": "another"})
    assert store.ops.get(operation_id)["publicationObservation"] == original
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(store.reconcile, "schedule", "account") for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]
    assert [result["state"] for result in results] == ["draft", "draft"]
    assert results[0]["receipt"] == results[1]["receipt"]
    assert calls == [original["channelReceiptId"]]


def test_current_operation_and_persisted_scope_must_agree_before_readback(original_draft):
    directory, _, descriptor, _ = original_draft
    store = ScheduleStore(directory, draft_reader=lambda *_: pytest.fail("changed operation was read"))
    with store.db() as db:
        db.execute("UPDATE entry SET descriptor=? WHERE id='schedule'",
                   (encode({**descriptor, "draftContentSha256": "9" * 64}),))
    result = store.reconcile("schedule", "account")
    assert result["state"] == "unknown"
    assert result["writeBarrier"]


def test_original_account_platform_must_match_before_readback(original_draft, monkeypatch):
    directory, _, _, _ = original_draft
    monkeypatch.setattr(directory, "get", lambda _: {"platform": "xiaohongshu"})
    store = ScheduleStore(directory, draft_reader=lambda *_: pytest.fail("wrong account platform"))
    assert store.reconcile("schedule", "account")["writeBarrier"]


def test_receipt_for_a_different_provider_draft_cannot_be_written(original_draft):
    directory, operation_id, descriptor, _ = original_draft
    store = ScheduleStore(directory)
    with pytest.raises(ValueError, match="草稿回执"):
        store.ops.remote_succeeded(operation_id, {
            "requestId": descriptor["requestId"], "channelReceiptId": "different-original",
        })
    assert store.ops.get(operation_id)["state"] == "unknown"
