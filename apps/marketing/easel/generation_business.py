"""Account-scoped, read-only observations of the original business operation.

The lookup key can only come from the original task. Model output and reviewer
comments never select an account, an operation or a receipt.
"""

from hashlib import sha256
import json
import re
import sqlite3

from fastapi import HTTPException

from .generation_capabilities import PUBLICATION

OPERATION = re.compile(
    r"(?:原操作(?:编号|号|\s*ID)?|操作(?:编号|号|\s*ID)|operation[_ ]?id)[\s：:=`\"]*"
    r"([0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})(?![\w-])",
    re.I,
)


def _scheduled(directory, account, platform, generation, operation):
    from .effect_recovery import stored_effect
    from .operations_inbox import ledger
    from .scheduled_effects import verified_delivery_receipt

    root = directory.root
    path = root / "publication-calendar" / "calendar.sqlite3"
    if path.parent.is_symlink():
        return None
    with ledger(path, "entry") as db:
        if db is None:
            return None
        row = db.execute(
            "SELECT * FROM entry WHERE account=? AND platform=? AND operation=?",
            (account, platform, operation),
        ).fetchone()
        if not row:
            return None
        descriptor = json.loads(row["descriptor"])
        if descriptor.get("generation") != generation or descriptor.get("mode") != "live":
            return None
        receipt, conflict = stored_effect(db, row)
        if conflict or not receipt:
            return None
        if receipt.get("effect") == "draft":
            return "draft", "原渠道已存草稿，尚未确认公开发表"
        if receipt.get("effect") == "accepted":
            return "accepted", "原渠道已受理，公开状态待核实"
        observed = verified_delivery_receipt(root, receipt, receipt.get("workLink"))
        if observed and observed["operationId"] == operation:
            return "published", "原渠道回执、工作版本与发表回读一致"
    return None


def _publication(web, account, platform, generation, operation):
    if len(operation) != 32:
        return None
    store = web._publish_store()
    folder = store.root / "operations" / operation
    if any(
        p.is_symlink() for p in (folder, folder.parent, folder / "operation.json", folder / "receipt.json")
    ):
        return None
    try:
        record = store.get(operation, recover_interrupted=False)
    except FileNotFoundError:
        return None
    payload = record["payload"]
    if (
        record["operation_id"] != operation
        or record["platform"] != platform
        or payload.get("accountId") != account
        or type(payload.get("bindingGeneration")) is not int
        or payload["bindingGeneration"] != generation
    ):
        return None
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    if record["payload_hash"] != sha256(encoded.encode()).hexdigest():
        return None
    state = record["state"]
    if state in ("prepared", "submitting", "unknown", "remote_succeeded"):
        return "pending", "原请求仍待核实，请在发布中心查回原操作，勿重新递交"
    if (
        state != "success"
        or record.get("local_record_state") != "complete"
        or not isinstance(record.get("receipt"), dict)
        or not record["receipt"]
    ):
        return None
    if platform == "douyin":
        verified = web._verified_feedback_operation(account, operation)
        if (
            verified.get("bindingGeneration") == generation
            and verified.get("platformVerification") == "verified"
        ):
            return "published", "原账号、发表回读及对应日历记录一致"
    return "recorded", "原操作已有回执，未核实公开状态"


def observe(contract, web=None):
    primary = contract.get("primarySkill")
    cap = next((s.get("capability") for s in contract["skills"] if s["name"] == primary), None)
    if not cap or cap["stage"] not in ("原业务核对", "原操作回查", "音色授权与登记"):
        return None
    unknown = dict(
        status="unverified",
        message=f"本轮仅核对答复。实际办理结果请在{cap['authority']}查看，未凭回复认定成功。",
    )
    ids = set(OPERATION.findall(contract["request"]))
    account, platform, generation = (
        contract["accountId"],
        contract["platform"],
        contract["bindingGeneration"],
    )
    if not web or not account or type(generation) is not int:
        return unknown
    try:
        current = web.OPERATING_ACCOUNTS.get(account)
        if current["platform"] != platform or current["bindingGeneration"] != generation:
            return unknown
        if primary == "skill-my-account":
            return dict(
                status="bound" if current["bound"] else "unbound",
                message=(
                    "当前经营账号已绑定，授权有效性另查" if current["bound"] else "当前经营账号尚未绑定渠道"
                ),
            )
        if len(ids) != 1 or generation < 1:
            return unknown
        if (
            primary not in ("skill-cross-platform-publish", "skill-publish-scheduler")
            and PUBLICATION.get(primary) != platform
        ):
            return unknown
        web._require_restored_outputs()
        operation = next(iter(ids))
        result = _scheduled(web.OPERATING_ACCOUNTS, account, platform, generation, operation)
        if not result:
            result = _publication(web, account, platform, generation, operation)
        if result:
            return dict(status=result[0], message=result[1], operationId=operation)
    except (AttributeError, KeyError, ValueError, TypeError, sqlite3.Error, OSError, HTTPException):
        return unknown
    return unknown
