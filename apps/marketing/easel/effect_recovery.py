"""Independent provider observations, bills, stop requests and adoption of an existing effect."""

from hashlib import sha256
import json

from fastapi import HTTPException

from .live_draft_receipt import validate_live_draft


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


CHANNEL_EFFECTS = {
    "draft": "draft",
    "submit": "accepted",
    "publish": "published",
}
RECEIPT_MISMATCH = "回执与原操作归属或预期效果不符，保持写屏障"
COMMITTED_STATES = frozenset((*CHANNEL_EFFECTS.values(), "manual_delivery"))
CANCEL_RECEIPT_MISMATCH = "取消回执无法核对，远端停止仍未确认"


def valid_cancel_receipt(operation, request, receipt):
    return (
        isinstance(receipt, dict)
        and receipt.get("operationId") == operation
        and receipt.get("cancelRequestId") == request
        and receipt.get("mode") == "simulation"
        and receipt.get("status") in ("request_received", "original_not_found")
        and "remoteStopped" in receipt
        and receipt["remoteStopped"] is None
    )


def checked_cancel_receipt(operation, request, raw):
    try:
        receipt = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return receipt if valid_cancel_receipt(operation, request, receipt) else None


def receipt_scope(entry, descriptor):
    action = descriptor["action"]
    if descriptor["mode"] == "live" and action == "draft" and any(
        descriptor.get(field) != entry[column] for field, column in (
            ("accountId", "account"), ("workId", "work"), ("subject", "subject"), ("platform", "platform"),
        )
    ):
        raise ValueError(RECEIPT_MISMATCH)
    return {
        "operationId": entry["operation"],
        "requestId": descriptor["requestId"],
        "accountId": entry["account"],
        "versionId": descriptor["versionId"],
        "bindingGeneration": descriptor["generation"],
        "subject": entry["subject"],
        "workId": entry["work"],
        "reviewId": descriptor["reviewId"],
        "platform": entry["platform"],
        "mode": descriptor["mode"],
        "effect": "manual_delivery" if action == "manual" else CHANNEL_EFFECTS[action],
        "filesSha256": sha256(canonical(descriptor["files"]).encode()).hexdigest(),
    }


def validate_receipt(entry, operation, receipt):
    descriptor = json.loads(entry["descriptor"])
    expected = receipt_scope(entry, descriptor)
    if (
        operation != entry["operation"]
        or not isinstance(receipt, dict)
        or any(
            type(receipt.get(key)) is not type(value) or receipt.get(key) != value
            for key, value in expected.items()
        )
    ):
        raise ValueError(RECEIPT_MISMATCH)
    if descriptor["mode"] == "live" and descriptor["action"] == "draft":
        validate_live_draft(descriptor, receipt)


def checked_effect(entry, receipt_entry, raw):
    if raw is None:
        return None, entry["state"] in COMMITTED_STATES
    try:
        receipt = json.loads(raw)
        if receipt_entry != entry["id"]:
            return None, True
        validate_receipt(entry, entry["operation"], receipt)
        if entry["state"] != receipt["effect"]:
            return None, True
    except (ValueError, KeyError, TypeError):
        return None, True
    return receipt, False


def stored_effect(db, entry):
    row = db.execute("SELECT entry,receipt FROM effect WHERE operation=?", (entry["operation"],)).fetchone()
    return checked_effect(entry, *(row if row else (None, None)))


def target_write_barrier(db, platform, account=None, subject=None, excluded=None):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "entry" not in tables:
        return None
    fee_barrier = ""
    if "charge_obligation" in tables:
        fee_barrier = """OR EXISTS(SELECT 1 FROM charge_obligation o
            WHERE o.operation=entry.operation AND o.status='unconfirmed' AND o.quote>0)"""
    target = "(? IS NULL OR id!=?) AND platform=?"
    args = (excluded, excluded, platform)
    if account is not None or subject is not None:
        target += " AND (account=? OR subject=?)"
        args += (account, subject)
    active = db.execute(
        f"""SELECT operation FROM entry WHERE {target}
            AND (state IN ('dispatching','unknown','record_pending') {fee_barrier}) LIMIT 1""",
        args,
    ).fetchone()
    if active:
        return active[0]
    if "cancellation_request" in tables:
        for operation, request, receipt in db.execute(
            f"""SELECT operation,request,receipt FROM cancellation_request
                WHERE operation IN (SELECT operation FROM entry WHERE {target})""",
            args,
        ):
            if checked_cancel_receipt(operation, request, receipt) is None:
                return operation
    if "effect" in tables:
        for entry in db.execute(
            f"""SELECT * FROM entry WHERE {target}
                AND state IN ('draft','accepted','published','manual_delivery')""", args,
        ):
            if stored_effect(db, entry)[1]:
                return entry["operation"]
    return None


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS charge_obligation(
        operation TEXT PRIMARY KEY,request TEXT NOT NULL,quote INTEGER NOT NULL,status TEXT NOT NULL,actual INTEGER,bill TEXT UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS provider_event(
        id TEXT PRIMARY KEY,operation TEXT NOT NULL,payload_sha TEXT NOT NULL,deliveries INTEGER NOT NULL,seen TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS effect_stop(
        operation TEXT PRIMARY KEY,reason TEXT NOT NULL,at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS cancellation_request(
        operation TEXT PRIMARY KEY,request TEXT UNIQUE NOT NULL,receipt TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS adopted_effect(
        operation TEXT PRIMARY KEY,version TEXT NOT NULL,review TEXT NOT NULL,adopted TEXT NOT NULL)""")


def reserve(db, descriptor):
    db.execute(
        "INSERT OR IGNORE INTO charge_obligation VALUES(?,?,?,'unconfirmed',NULL,NULL)",
        (descriptor["operationId"], descriptor["requestId"], descriptor["feeCents"]),
    )


def no_send(db, operation):
    db.execute(
        "UPDATE charge_obligation SET status='not_submitted',actual=0 WHERE operation=? AND bill IS NULL",
        (operation,),
    )


def billing_status(db, entry):
    """A verified live draft can have an explicit zero quote without a provider invoice."""
    row = db.execute(
        "SELECT request,quote,status,actual,bill FROM charge_obligation WHERE operation=?",
        (entry["operation"],),
    ).fetchone()
    if row is None:
        return None
    billing = dict(row)
    request = billing.pop("request")
    if entry["state"] != "draft":
        return billing
    descriptor = json.loads(entry["descriptor"])
    if descriptor.get("mode") != "live":
        return billing
    if request != descriptor.get("requestId"):
        return dict(billing, status="unconfirmed", actual=None, bill=None)
    if (billing["status"] == "unconfirmed" and billing["quote"] == entry["fee"] == 0
            and billing["actual"] is None and billing["bill"] is None
            and descriptor.get("wechatDraftPreparationId") and not stored_effect(db, entry)[1]):
        billing["status"] = "zero_quote"
    return billing


def status(db, entry):
    op = entry["operation"]
    bill = billing_status(db, entry)
    stop = db.execute(
        "SELECT reason,at FROM effect_stop WHERE operation=?", (op,)
    ).fetchone()
    cancel = db.execute(
        "SELECT request,receipt FROM cancellation_request WHERE operation=?", (op,)
    ).fetchone()
    adopted = db.execute(
        "SELECT version,review,adopted FROM adopted_effect WHERE operation=?", (op,)
    ).fetchone()
    acknowledgement = None
    stop_reason = stop["reason"] if stop else None
    if cancel:
        acknowledgement = checked_cancel_receipt(op, cancel["request"], cancel["receipt"])
        if cancel["receipt"] is not None and acknowledgement is None:
            stop_reason = CANCEL_RECEIPT_MISMATCH
    return {
        "billing": bill
        if bill
        else {
            "quote": entry["fee"],
            "actual": 0 if entry["state"] == "manual_delivery" else None,
            "status": "local"
            if entry["state"] == "manual_delivery"
            else "unreported"
            if entry["state"]
            in (
                "accepted",
                "published",
                "draft",
                "unknown",
                "record_pending",
                "dispatching",
            )
            else "not_submitted",
            "bill": None,
        },
        "remoteStop": {
            **dict(stop),
            "reason": stop_reason,
            "cancelRequestId": cancel[0] if cancel else None,
            "channelAcknowledgement": acknowledgement,
        }
        if stop
        else None,
        "adoption": dict(adopted) if adopted else None,
        "callbacks": [
            dict(r)
            for r in db.execute(
                "SELECT id,deliveries,seen FROM provider_event WHERE operation=? ORDER BY rowid",
                (op,),
            )
        ],
    }


def apply_event(db, entry, event, at):
    """The envelope must come from the owned channel reader, never from a browser-supplied receipt."""
    op = entry["operation"]
    d = json.loads(entry["descriptor"])
    receipt_row = db.execute(
        "SELECT receipt FROM effect WHERE operation=?", (op,)
    ).fetchone()
    if not receipt_row or not event:
        return
    receipt = json.loads(receipt_row[0])
    if any(
        event.get(k) != v
        for k, v in {
            "operationId": op,
            "requestId": d["requestId"],
            "accountId": entry["account"],
            "platform": entry["platform"],
            "bindingGeneration": d["generation"],
            "subject": d["subject"],
            "versionId": d["versionId"],
            "reviewId": d["reviewId"],
            "channelReceiptId": receipt.get("channelReceiptId"),
            "mode": receipt.get("mode"),
        }.items()
    ):
        raise HTTPException(409, "渠道回调与原请求、绑定或回执不匹配")
    fee = event.get("feeCents")
    if (
        type(fee) is not int
        or fee < 0
        or not event.get("invoiceId")
        or not event.get("eventId")
    ):
        raise HTTPException(409, "渠道账单或事件标识不完整")
    sig = sha256(canonical(event).encode()).hexdigest()
    seen = db.execute(
        "SELECT operation,payload_sha FROM provider_event WHERE id=?",
        (event["eventId"],),
    ).fetchone()
    if seen and (seen["operation"], seen["payload_sha"]) != (op, sig):
        raise HTTPException(409, "同一渠道事件的归属或载荷发生变化")
    existing = db.execute(
        "SELECT actual,bill FROM charge_obligation WHERE operation=?", (op,)
    ).fetchone()
    if not existing:
        # Older effects had a stored quote but no separate bill obligation.
        reserve(
            db,
            {"operationId": op, "requestId": d["requestId"], "feeCents": entry["fee"]},
        )
    elif existing["bill"] is not None and (existing["bill"], existing["actual"]) != (
        event["invoiceId"],
        fee,
    ):
        raise HTTPException(409, "原请求已有不同的账单观察")
    owner = db.execute(
        "SELECT operation FROM charge_obligation WHERE bill=?", (event["invoiceId"],)
    ).fetchone()
    if owner and owner[0] != op:
        raise HTTPException(409, "渠道账单已归属于其他操作")
    db.execute(
        """INSERT INTO provider_event VALUES(?,?,?,1,?) ON CONFLICT(id)
        DO UPDATE SET deliveries=deliveries+1""",
        (event["eventId"], op, sig, at),
    )
    db.execute(
        "UPDATE charge_obligation SET status='observed',actual=?,bill=? WHERE operation=?",
        (fee, event["invoiceId"], op),
    )
    # The quote reserved pre-dispatch is replaced by the observed charge, never added again.
    db.execute("UPDATE entry SET fee=? WHERE operation=?", (fee, op))


def make_event(receipt):
    return {
        k: receipt[k]
        for k in (
            "operationId",
            "requestId",
            "accountId",
            "platform",
            "bindingGeneration",
            "subject",
            "versionId",
            "reviewId",
            "channelReceiptId",
            "mode",
            "feeCents",
        )
    } | {
        "eventId": "offline-event-" + receipt["operationId"],
        "invoiceId": "offline-bill-" + receipt["operationId"],
    }
