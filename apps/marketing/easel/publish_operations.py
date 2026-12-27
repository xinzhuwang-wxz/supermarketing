"""Durable publication attempts and local receipt recovery.

Hold ``execution`` across the platform runner. A resumed request only reads its
existing operation. ``record_local`` callbacks must upsert by operation ID because
a process can stop after the callback commits and before its result is saved.
"""
from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Callable, Iterator
import uuid

from .file_lock import FileLock as _FileLock
from .harnesses.store import read_json, write_json
from .live_draft_receipt import draft_id_for_readback, validate_acknowledged_draft


class OperationConflict(ValueError):
    """The idempotency key already belongs to different publication content."""


class OperationStateError(ValueError):
    """The operation cannot perform the requested state transition."""


def verified_payload(record):
    """Do not let a partial restore silently turn a named request into a local one."""
    try:
        payload = record["payload"]
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        key = json.dumps([record["platform"], record["idempotency_key"]])
        if (not isinstance(payload, dict) or hashlib.sha256(raw.encode()).hexdigest() != record["payload_hash"]
                or hashlib.sha256(key.encode()).hexdigest()[:32] != record["operation_id"]):
            raise ValueError
        owner, generation = payload.get("accountId"), payload.get("bindingGeneration")
        if owner is not None and (not isinstance(owner, str) or not owner):
            raise ValueError
        if generation is not None and (not owner or type(generation) is not int or generation <= 0):
            raise ValueError
        return payload
    except (KeyError, ValueError, TypeError):
        raise OperationStateError("原操作身份或载荷无法核对，请保留记录，勿重复提交。") from None


class PublishOperations:
    """Persist operations below a dedicated publication directory."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _directory(self, operation_id: str) -> Path:
        if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
            raise ValueError("Invalid publication operation ID")
        directory = self.root / "operations" / operation_id
        if not directory.resolve().is_relative_to(self.root):
            raise ValueError("Publication operation path escapes its directory")
        return directory

    def _path(self, operation_id: str, name: str) -> Path:
        path = self._directory(operation_id) / name
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Publication state path escapes its directory")
        return path

    def paths(self, operation_id: str) -> dict[str, Path]:
        """Return private runner status and SMS paths for an existing operation."""
        self.get(operation_id)
        return {"status": self._path(operation_id, "runner-status.json"),
                "code": self._path(operation_id, "sms.code")}

    def _lock(self, operation_id: str) -> _FileLock:
        return _FileLock(self._path(operation_id, "state.lock"))

    def _read(self, operation_id: str) -> dict:
        record = read_json(self._path(operation_id, "operation.json"))
        if not record:
            raise FileNotFoundError("Publication operation does not exist")
        if record.get("operation_id") != operation_id or record.get("schema_version") != 1:
            raise OperationStateError("Invalid publication operation record")
        return record

    def _save(self, record: dict) -> dict:
        record["updated_at"] = time.time()
        write_json(self._path(record["operation_id"], "operation.json"), record)
        return record

    def create(self, platform: str, payload: dict, idempotency_key: str | None = None) -> tuple[dict, bool]:
        """Create once per platform/key, rejecting changed content for a reused key."""
        if not isinstance(platform, str) or not platform:
            raise ValueError("Publication platform is required")
        if not isinstance(payload, dict):
            raise ValueError("Publication payload must be an object")
        key = idempotency_key if idempotency_key is not None else uuid.uuid4().hex
        if not isinstance(key, str) or not key.strip() or len(key) > 256:
            raise ValueError("Idempotency key must contain 1–256 characters")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        operation_id = hashlib.sha256(json.dumps([platform, key]).encode()).hexdigest()[:32]
        with self._lock(operation_id):
            path = self._path(operation_id, "operation.json")
            if path.exists():
                existing = self._read(operation_id)
                if existing["payload_hash"] != digest:
                    raise OperationConflict("Idempotency key already used with different publication content")
                created = False
            else:
                existing = self._save({
                    "schema_version": 1, "operation_id": operation_id,
                    "platform": platform, "idempotency_key": key,
                    "payload_hash": digest, "payload": json.loads(canonical),
                    "state": "prepared", "local_record_state": "pending",
                    "created_at": time.time(), "message": "",
                })
                created = True
        return self.get(operation_id), created

    def find(self, platform: str, key: str) -> dict | None:
        """Look up a prior exact intent without creating a new operation directory."""
        operation_id = hashlib.sha256(json.dumps([platform, key]).encode()).hexdigest()[:32]
        if not self._path(operation_id, "operation.json").is_file():
            return None
        return self.get(operation_id)

    def _receipt_view(self, record: dict) -> dict:
        """Overlay a durable receipt without touching the execution state on disk."""
        receipt = read_json(self._path(record["operation_id"], "receipt.json"))
        if receipt:
            record["receipt"] = receipt["receipt"]
            record["state"] = "success" if record["local_record_state"] == "complete" else "remote_succeeded"
        return record

    def matching_intents(self, platform: str, prefix: str) -> list[dict]:
        """Read prior receipts for an intent family without recovering runners."""
        matches = []
        for path in (self.root / "operations").glob("*/operation.json"):
            operation_id = path.parent.name
            if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
                continue
            try:
                record = self._read(operation_id)
                if (
                    record["platform"] == platform
                    and record["idempotency_key"].startswith(prefix)
                ):
                    matches.append(self._receipt_view(record))
            except FileNotFoundError:
                # An operation can vanish during archive maintenance.
                continue
        return sorted(matches, key=lambda row: row["created_at"], reverse=True)

    def get(self, operation_id: str, *, recover_interrupted: bool = True) -> dict:
        """Read persisted state and detect interrupted submissions without resending."""
        if not recover_interrupted:
            return self._receipt_view(self._read(operation_id))
        with self._lock(operation_id):
            record = self._receipt_view(self._read(operation_id))
            if record["state"] == "submitting":
                execution = _FileLock(self._path(operation_id, "execution.lock"))
                if execution.acquire(blocking=False):
                    execution.close()
                    record["state"] = "unknown"
                    action = "存草稿" if record["platform"] == "wechat-oa" or (
                        record["platform"] == "toutiao" and record["payload"].get("draft")) else "发布"
                    record["message"] = f"{action}进程已中断，结果待核实。请先到平台后台核对。"
                    self._save(record)
            return record

    @contextmanager
    def execution(self, operation_id: str) -> Iterator[bool]:
        """Claim a prepared operation exactly once while holding its process lock."""
        execution = _FileLock(self._path(operation_id, "execution.lock"))
        claimed = execution.acquire(blocking=False)
        if not claimed:
            yield False
            return
        try:
            with self._lock(operation_id):
                record = self._read(operation_id)
                claimed = record["state"] == "prepared"
                if claimed:
                    record["state"] = "submitting"
                    if record.pop("retryableBeforeSubmit", False):
                        record["message"] = ""
                    self._save(record)
            yield claimed
        finally:
            try:
                if claimed:
                    with self._lock(operation_id):
                        record = self._read(operation_id)
                        if record["state"] == "submitting" and not self._path(operation_id, "receipt.json").exists():
                            record["state"] = "unknown"
                            record["message"] = "发布结果待核实，请先核对平台。"
                            self._save(record)
            finally:
                execution.close()

    def mark_unknown(self, operation_id: str, message: str, *,
                     publication_observation: dict | None = None) -> dict:
        return self._finish(operation_id, "unknown", message, publication_observation=publication_observation)

    def refresh_douyin_observation(self, operation_id: str, observation: dict, message: str) -> dict:
        """Reconcile an original work without issuing another platform write."""
        with self._lock(operation_id):
            record = self._read(operation_id)
            previous = record.get("publicationObservation") or {}
            if (record["platform"] != "douyin" or record["state"] != "unknown"
                    or self._path(operation_id, "receipt.json").exists()
                    or not previous.get("workId") or previous["workId"] != observation["workId"]
                    or (observation["status"] == "unknown" and previous.get("status") != "unknown")):
                return record
            record.update(publicationObservation=observation, message=message)
            if observation["status"] == "published":
                receipt = {"draft": False, "source": "work-readback", "publicationObservation": observation}
                write_json(self._path(operation_id, "receipt.json"), {"receipt": receipt})
                record.update(receipt=receipt, state="remote_succeeded")
            return self._save(record)

    def release_unsubmitted(self, operation_id: str, message: str) -> dict:
        """Return a claimed operation to prepared while its execution lock is held."""
        with self._lock(operation_id):
            record = self._read(operation_id)
            if record["state"] != "submitting" or self._path(operation_id, "receipt.json").exists():
                raise OperationStateError("Publication cannot be released before submission")
            record.update(state="prepared", message=message, retryableBeforeSubmit=True)
            return self._save(record)

    def mark_failed(self, operation_id: str, message: str) -> dict:
        """Record a confirmed failure only when the runner excludes remote success."""
        return self._finish(operation_id, "failed", message)

    def _finish(self, operation_id: str, state: str, message: str, *,
                publication_observation: dict | None = None) -> dict:
        with self._lock(operation_id):
            record = self._read(operation_id)
            if self._path(operation_id, "receipt.json").exists():
                raise OperationStateError("Publication already has a successful remote receipt")
            if record["state"] not in ("submitting", "unknown"):
                raise OperationStateError("Publication is not awaiting a remote result")
            record.update(state=state, message=message)
            if publication_observation is not None:
                payload = record["payload"]
                if payload.get("mode") == "live" and payload.get("action") == "draft":
                    draft_id_for_readback(payload, publication_observation)
                    previous = record.get("publicationObservation")
                    if previous is not None and previous != publication_observation:
                        raise OperationConflict("原公众号草稿标识已确认，不能换用另一回执")
                record["publicationObservation"] = publication_observation
            return self._save(record)

    def remote_succeeded(self, operation_id: str, receipt: dict) -> dict:
        """Save the platform receipt before attempting the local calendar record."""
        if not isinstance(receipt, dict) or not receipt:
            raise ValueError("A nonempty platform receipt is required")
        with self._lock(operation_id):
            record = self._read(operation_id)
            if record["state"] not in ("submitting", "unknown", "remote_succeeded", "success"):
                raise OperationStateError("Publication has not been submitted")
            payload = record["payload"]
            if payload.get("mode") == "live" and payload.get("action") == "draft":
                validate_acknowledged_draft(payload, record.get("publicationObservation"), receipt)
            path = self._path(operation_id, "receipt.json")
            previous = read_json(path)
            if previous and previous["receipt"] != receipt:
                raise OperationConflict("Publication already has a different remote receipt")
            write_json(path, {"receipt": receipt})
            record.update(receipt=receipt, state="remote_succeeded", message="远端发布成功，本地记录待完成。")
            if record["local_record_state"] == "complete":
                record["state"] = "success"
            return self._save(record)

    def replace_invalid_receipt(
        self,
        operation_id: str,
        expected: dict,
        replacement: dict,
        validate: Callable[[dict], None],
        allow_replacement: Callable[[], AbstractContextManager[bool]],
    ) -> bool:
        """Archive and replace a rejected pending receipt after independent readback."""
        validate(replacement)
        with self._lock(operation_id):
            record = self._read(operation_id)
            path = self._path(operation_id, "receipt.json")
            envelope = read_json(path)
            if "receipt" not in envelope:
                return False
            stored = envelope["receipt"]
            try:
                validate(stored)
            except ValueError:
                if (
                    stored != expected
                    or record["local_record_state"] not in ("pending", "failed")
                    or record["state"] not in ("submitting", "unknown", "remote_succeeded")
                ):
                    return False
            else:
                return stored == replacement
            with allow_replacement() as allowed:
                if not allowed:
                    return False

                # Keep the original inode before replacing the active file.
                archive = self._path(operation_id, "receipt.invalid.json")
                try:
                    archive.hardlink_to(path)
                except FileExistsError:
                    if archive.read_bytes() != path.read_bytes():
                        return False
                write_json(path, {"receipt": replacement})
                return True

    def record_local(self, operation_id: str, callback: Callable[[str, dict], object]) -> dict:
        """Retry only a local, operation-ID-idempotent receipt/calendar upsert."""
        with self._lock(operation_id):
            record = self._read(operation_id)
            receipt = read_json(self._path(operation_id, "receipt.json"))
            if not receipt:
                raise OperationStateError("Remote publication success has not been confirmed")
            if record["local_record_state"] == "complete":
                record["receipt"] = receipt["receipt"]
                return record
            record.update(state="remote_succeeded", receipt=receipt["receipt"])
            try:
                result = callback(operation_id, receipt["receipt"])
                if result is False:
                    raise OSError("Local publication record was rejected")
            except Exception as error:
                record.update(local_record_state="failed", message=f"远端发布成功，本地记录失败：{error}")
                self._save(record)
                return record
            record.update(state="success", local_record_state="complete", message="发布成功，本地记录已保存。")
            return self._save(record)
