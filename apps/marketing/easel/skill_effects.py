"""Local request identity and receipts for direct skill actions."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

from fastapi import HTTPException

from .publish_operations import PublishOperations
from .recovery import skill_recovery
from .recovery_fence import before_dispatch, require_dispatch, running_writer
from .runtime_control import runtime_directory


def _fingerprint(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _operations_root() -> Path:
    operations = os.environ.get("SUPERMARKETING_OPERATIONS_DIR")
    return Path(operations) if operations else runtime_directory() / "operations"


def _store(operations: Path | None = None) -> PublishOperations:
    directory = (operations if operations is not None else _operations_root()) / "skill-effects"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return PublishOperations(directory)


def execute(kind, request, operation_key, submit) -> dict:
    """Make one submission and persist only a fingerprint and safe receipt."""
    operations = _operations_root()
    store = _store(operations)
    fingerprint = _fingerprint(request)
    if operation_key is not None and (not operation_key.strip() or len(operation_key) > 256):
        raise ValueError("操作键必须包含 1–256 个字符")
    key = f"request:{fingerprint}" if operation_key is None else f"key:{_fingerprint(operation_key)}"
    with running_writer(operations):
        record, _ = store.create(kind, {"request_fingerprint": fingerprint}, key)
        if record["state"] != "prepared":
            return record
        operation_id = record["operation_id"]
        try:
            require_dispatch(operations)
        except HTTPException as blocked:
            return {**record, "message": blocked.detail}
        with store.execution(operation_id) as claimed:
            if claimed:
                try:
                    before_dispatch(
                        operations, f"skill:{kind}", operation_id, {"operationId": operation_id},
                    )
                except HTTPException as blocked:
                    if blocked.status_code in (423, 503):
                        return store.release_unsubmitted(operation_id, str(blocked.detail))
                    return store.mark_unknown(operation_id, str(blocked.detail))
                receipt = submit()
                if receipt:
                    store.remote_succeeded(operation_id, receipt)
                    return store.record_local(operation_id, lambda _id, _receipt: None)
                store.mark_unknown(operation_id, "外部回执待核实")
    return store.get(operation_id)


def _public_record(record: dict, recovered=None) -> dict:
    status = record["state"]
    result = {"operation_id": record["operation_id"], "state": status}
    if status in ("remote_succeeded", "success"):
        result["receipt"] = record["receipt"]
    elif status == "unknown":
        result["message"] = "未收到确认回执，请先核对原操作。再次提交相同请求将查询本地状态。"
    elif status == "prepared" and record.get("message"):
        result["message"] = record["message"]
    if status in ("prepared", "unknown"):
        projection = recovered or skill_recovery(
            _operations_root(), record["platform"], record["operation_id"],
        )
        if projection:
            result["recovery"] = projection
    return result


def status(kind: str, operation_id: str) -> int:
    missing = "找不到该技能的操作记录。"
    recovered = None
    try:
        record = _store().get(operation_id)
    except ValueError:
        raise SystemExit(missing) from None
    except FileNotFoundError:
        recovered = skill_recovery(_operations_root(), kind, operation_id)
        if not recovered:
            raise SystemExit(missing) from None
        record = {"operation_id": operation_id, "platform": kind, "state": "unknown"}
    if record["platform"] != kind:
        raise SystemExit(missing)
    print(json.dumps(_public_record(record, recovered), ensure_ascii=False))
    return 0


def receipt_or_exit(record: dict) -> dict:
    result = _public_record(record)
    if "receipt" not in result:
        raise SystemExit(json.dumps(result, ensure_ascii=False))
    print(f"操作 ID {result['operation_id']}", file=sys.stderr)
    return result["receipt"]
