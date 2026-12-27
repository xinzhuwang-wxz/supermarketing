"""Dispatch approved creative versions once and reconcile the original channel operation."""

import asyncio
from collections import deque
from contextlib import closing, contextmanager, ExitStack, nullcontext
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit
import sqlite3
from threading import Event
from typing import Literal
from uuid import UUID, uuid5, NAMESPACE_URL

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from .creative_versions import CreativeStore
from .creative_approval import match_manifest
from .dispatch_authority import DispatchAuthority, has_table, readonly
from .manual_deliveries import Deliveries, ExportRequest, ManualDeclaration, manual_target
from .operating_accounts_api import selected_account
from .publish_operations import OperationConflict, PublishOperations
from .work_allocation import BUSINESS_TIMEZONE
from . import calendar_stop_journal, effect_recovery
from .effect_recovery import CHANNEL_EFFECTS, validate_receipt
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .live_draft_receipt import (
    WECHAT_DRAFT_EVIDENCE,
    draft_id_for_readback,
    validate_acknowledged_draft,
    verified_draft_evidence,
)
from .postgres_draft_handoff import HandoffPending
from .recovery import calendar_read_only_reason
from .recovery_fence import running_writer


class _DispatchPaused(Exception):
    """The independent guard refused the original request before registration."""


def verified_delivery_receipt(root, delivery_metadata, canonical_work_link):
    """Read a completed live provider readback; declarations and offline fixtures cannot satisfy it."""
    path = Path(root) / "publication-calendar/calendar.sqlite3"
    if not canonical_work_link or not path.is_file():
        return None
    keymap = {
        "accountId": "accountId",
        "platform": "platform",
        "bindingGeneration": "bindingGeneration",
        "workId": "workId",
        "versionId": "versionId",
        "reviewId": "reviewId",
    }
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='effect'"
        ).fetchone():
            return None
        rows = db.execute(
            """SELECT e.*,x.receipt AS effect_receipt,x.entry AS effect_entry
            FROM effect x JOIN entry e ON e.operation=x.operation
            WHERE e.account=? AND e.work=? AND e.platform=? AND e.state='published' ORDER BY x.rowid DESC""",
            (
                delivery_metadata.get("accountId"),
                delivery_metadata.get("workId"),
                delivery_metadata.get("platform"),
            ),
        )
        for row in rows:
            r, invalid = effect_recovery.checked_effect(row, row["effect_entry"], row["effect_receipt"])
            if invalid or not r:
                continue
            try:
                source = urlsplit(str(r.get("sourceUrl") or ""))
            except ValueError:
                continue
            if (
                r.get("mode") != "live"
                or r.get("effect") != "published"
                or r.get("readbackVerified") is not True
                or not r.get("channelReceiptId")
                or not r.get("operationId")
                or r["operationId"] != row["operation"]
                or (
                    delivery_metadata.get("subjectAtExport")
                    and delivery_metadata["subjectAtExport"] != r.get("subject")
                )
                or r.get("workLink") != canonical_work_link
                or source.scheme != "https"
                or not source.hostname
                or source.username
                or source.password
                or not all(
                    delivery_metadata.get(k) is not None
                    and r.get(v) == delivery_metadata[k]
                    for k, v in keymap.items()
                )
            ):
                continue
            try:
                if not datetime.fromisoformat(r.get("observedAt", "")).tzinfo:
                    continue
            except (TypeError, ValueError):
                continue
            return {
                k: r[k]
                for k in (
                    "mode",
                    "effect",
                    "readbackVerified",
                    "channelReceiptId",
                    "sourceUrl",
                    "observedAt",
                    "workLink",
                    "operationId",
                    *keymap,
                )
            }
    return None


class ScheduleChange(BaseModel):
    confirmedBriefRevision: int | None = Field(default=None, ge=1, strict=True, exclude_if=lambda v: v is None)
    intentId: UUID
    dueAt: AwareDatetime
    onTimeUntil: AwareDatetime
    expiresAt: AwareDatetime


class Plan(ScheduleChange):
    workId: UUID
    versionId: UUID
    reviewId: UUID
    generation: int = Field(ge=0)
    action: Literal["draft", "submit", "publish", "manual"]
    maxFeeCents: int = Field(default=0, ge=0, le=10**9)
    fault: Literal["", "before_send", "after_accept", "after_receipt"] = ""


class QueueWeChatDraft(ScheduleChange):
    model_config = ConfigDict(extra="forbid")
    maxFeeCents: int = Field(default=0, ge=0, le=10**9, strict=True)


class Handoff(BaseModel):
    actor: str = Field(min_length=1, max_length=100)
    recipient: str = Field(min_length=1, max_length=100)


class RecoveryEvidenceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int = Field(gt=0, strict=True)
    request: str = Field(min_length=1, max_length=512)
    outcome: Literal["confirmed", "not_sent"]
    evidence: str = Field(min_length=1, max_length=4000)
    receipt: dict | None = None


class RecoveryEvidence(RecoveryEvidenceEntry):
    watermark: int = Field(gt=0, strict=True)


class RecoveryEvidenceBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watermark: int = Field(gt=0, strict=True)
    entries: list[RecoveryEvidenceEntry] = Field(min_length=1, max_length=100)


class AccountRecoveryEvidenceBatch(RecoveryEvidenceBatch):
    includeCoverage: bool = False


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


RECOVERY_REVIEW = "旧恢复水位缺少排期停发记录，请重新改期或撤回。"


def schedule_scope(entry):
    return {
        "schedule": entry["id"], "request": json.loads(entry["descriptor"]).get("requestId"),
        "operation": entry["operation"], "account": entry["account"], "platform": entry["platform"],
    }


def apply_recovery_stop(db, entry, stop, at):
    scope = schedule_scope(entry)
    if any(scope[field] != stop[field] for field in scope):
        raise ValueError("Calendar stop does not match the original schedule")
    if entry["state"] not in ("scheduled", "paused"):
        return
    state = stop["state"]
    reason = ("原排期已改期并停止执行；此恢复副本没有新排期。"
              if state == "superseded" else "已从独立停发日志确认撤回。")
    db.execute("UPDATE entry SET state=?,reason=? WHERE id=?", (state, reason, entry["id"]))
    db.execute("INSERT INTO decision(entry,kind,at,detail) VALUES(?,?,?,?)",
               (entry["id"], state, at, reason))


def project_recovered_calendar(operations, stops, *, legacy_cut):
    """Project only stopped or quarantined pending rows during offline release."""
    path = Path(operations) / "publication-calendar/calendar.sqlite3"
    if not path.is_file():
        return
    by_schedule = {stop["schedule"]: stop for stop in stops}
    at = stamp(now())
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='entry'").fetchone():
            return
        for e in db.execute("SELECT * FROM entry WHERE state IN ('scheduled','paused')"):
            stop = by_schedule.get(e["id"])
            if stop:
                apply_recovery_stop(db, e, stop, at)
            elif legacy_cut and not recovery_review_required(db, e["id"]):
                db.execute("UPDATE entry SET state='paused',reason=? WHERE id=?", (RECOVERY_REVIEW, e["id"]))
                db.execute("INSERT INTO decision(entry,kind,at,detail) VALUES(?,?,?,?)",
                           (e["id"], "recovery_review", at, RECOVERY_REVIEW))


def recovery_review_required(db, key):
    return db.execute(
        "SELECT 1 FROM decision WHERE entry=? AND kind='recovery_review' LIMIT 1", (key,)
    ).fetchone() is not None


def now():
    return datetime.now(timezone.utc)


def offline_enabled():
    return os.environ.get("SUPERMARKETING_RUN_FIXTURES") == "1"


class ReceiptUnavailable(ConnectionError):
    """Remote acceptance committed before the response was delivered."""


class OfflineChannel:
    """A separate, queryable channel boundary with an append-only submission counter."""

    def __init__(self, root):
        self.root = root

    @contextmanager
    def db(self):
        with closing(
            sqlite3.connect(self.root / "offline-channel.sqlite3", timeout=15)
        ) as db:
            db.row_factory = sqlite3.Row
            db.executescript("""CREATE TABLE IF NOT EXISTS submissions(seq INTEGER PRIMARY KEY,operation TEXT,request TEXT);
             CREATE TABLE IF NOT EXISTS channel_receipt(operation TEXT PRIMARY KEY,body TEXT NOT NULL);
             CREATE TABLE IF NOT EXISTS channel_invoice(operation TEXT PRIMARY KEY,callback TEXT NOT NULL);
             CREATE TABLE IF NOT EXISTS cancel_submission(seq INTEGER PRIMARY KEY,operation TEXT,request TEXT);
             CREATE TABLE IF NOT EXISTS cancel_receipt(request TEXT PRIMARY KEY,body TEXT NOT NULL);""")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def send(self, descriptor):
        if not offline_enabled():
            raise HTTPException(409, "离线渠道未启用")
        operation = descriptor["operationId"]
        with self.db() as db:
            db.execute(
                "INSERT INTO submissions(operation,request) VALUES(?,?)",
                (operation, descriptor["requestId"]),
            )
            receipt = {
                "operationId": operation,
                "requestId": descriptor["requestId"],
                "accountId": descriptor["accountId"],
                "bindingGeneration": descriptor["generation"],
                "subject": descriptor["subject"],
                "mode": "simulation",
                "effect": CHANNEL_EFFECTS[descriptor["action"]],
                "versionId": descriptor["versionId"],
                "workId": descriptor["workId"],
                "reviewId": descriptor["reviewId"],
                "filesSha256": sha256(encode(descriptor["files"]).encode()).hexdigest(),
                "platform": descriptor["platform"],
                "channelReceiptId": "offline-" + operation,
                "feeCents": descriptor["feeCents"],
            }
            db.execute(
                "INSERT OR IGNORE INTO channel_receipt VALUES(?,?)",
                (operation, encode(receipt)),
            )
            # Count every inbound send, even when the channel deduplicates its effect.
            receipt = json.loads(
                db.execute(
                    "SELECT body FROM channel_receipt WHERE operation=?", (operation,)
                ).fetchone()[0]
            )
            db.execute(
                "INSERT OR IGNORE INTO channel_invoice VALUES(?,?)",
                (operation, encode(effect_recovery.make_event(receipt))),
            )
        if descriptor["fault"] == "after_accept":
            raise ReceiptUnavailable("受理后离线连接中断")
        return receipt

    def request_stop(self, operation, request_id):
        if not offline_enabled():
            raise HTTPException(403, "离线渠道未启用")
        with self.db() as db:
            db.execute(
                "INSERT INTO cancel_submission(operation,request) VALUES(?,?)",
                (operation, request_id),
            )
            found = db.execute(
                "SELECT 1 FROM channel_receipt WHERE operation=?", (operation,)
            ).fetchone()
            result = {
                "operationId": operation,
                "cancelRequestId": request_id,
                "mode": "simulation",
                "status": "request_received" if found else "original_not_found",
                "remoteStopped": None,
            }
            db.execute(
                "INSERT OR IGNORE INTO cancel_receipt VALUES(?,?)",
                (request_id, encode(result)),
            )
        return self.stop_receipt(request_id)

    def stop_receipt(self, request_id):
        with self.db() as db:
            old = db.execute(
                "SELECT body FROM cancel_receipt WHERE request=?", (request_id,)
            ).fetchone()
            return json.loads(old[0]) if old else None

    def callback(self, operation):
        with self.db() as db:
            row = db.execute(
                "SELECT callback FROM channel_invoice WHERE operation=?", (operation,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def read(self, operation):
        with self.db() as db:
            row = db.execute(
                "SELECT body FROM channel_receipt WHERE operation=?", (operation,)
            ).fetchone()
            return json.loads(row[0]) if row else None


class ScheduleStore:
    def __init__(self, directory, *, draft_reader=None, draft_writer=None, draft_quote=None,
                 draft_media_checker=None, draft_handoff=None):
        self.directory = directory
        self.authority = DispatchAuthority(directory, shared_wechat_draft=draft_handoff is not None)
        self.root = directory.root / "publication-calendar"
        self.creatives = CreativeStore(directory)
        self.ops = PublishOperations(self.root)
        self.channel = OfflineChannel(self.root)
        self.draft_reader = draft_reader
        self.draft_writer = draft_writer
        self.draft_quote = draft_quote
        self.draft_media_checker = draft_media_checker
        self.draft_handoff = draft_handoff

    def recovery_read_only(self):
        return calendar_read_only_reason(self.directory.root)

    def require_calendar_writer(self):
        reason = self.recovery_read_only()
        if reason == "unavailable":
            raise HTTPException(503, "暂时无法核对独立操作日志的排期写权限。")
        if reason:
            raise HTTPException(423, "此实例的排期写权限已封存或转移。请在当前经营实例操作。")

    @contextmanager
    def db(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "calendar.sqlite3", timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
              CREATE TABLE IF NOT EXISTS entry(id TEXT PRIMARY KEY,intent TEXT,account TEXT,work TEXT,platform TEXT,
                subject TEXT,operation TEXT UNIQUE,state TEXT,due TEXT,ontime TEXT,expires TEXT,signature TEXT,
                descriptor TEXT,fee INTEGER NOT NULL DEFAULT 0,reason TEXT DEFAULT '',UNIQUE(account,intent));
              CREATE INDEX IF NOT EXISTS due_entries ON entry(state,due);
              CREATE TABLE IF NOT EXISTS decision(seq INTEGER PRIMARY KEY,entry TEXT,kind TEXT,at TEXT,detail TEXT);
              CREATE TABLE IF NOT EXISTS intent_alias(account TEXT,intent TEXT,signature TEXT,entry TEXT NOT NULL,PRIMARY KEY(account,intent));
              CREATE TABLE IF NOT EXISTS schedule_replacement(original TEXT PRIMARY KEY,replacement TEXT UNIQUE NOT NULL);
              CREATE TABLE IF NOT EXISTS handoff(entry TEXT PRIMARY KEY, delivery TEXT, digest TEXT, downloaded INTEGER NOT NULL DEFAULT 0);
              CREATE TABLE IF NOT EXISTS effect(operation TEXT PRIMARY KEY,entry TEXT UNIQUE,receipt TEXT NOT NULL);
            """)
            effect_recovery.setup(db)
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def fixture(self):
        if not offline_enabled():
            return {}
        path = self.root / "fixture.json"
        try:
            return json.loads(path.read_text()) if path.exists() else {}
        except (ValueError, OSError):
            raise HTTPException(503, "离线渠道配置不可读") from None

    def clock(self):
        clock = self.fixture().get("now")
        if clock:
            try:
                value = datetime.fromisoformat(clock)
                if not value.tzinfo:
                    raise ValueError
                return value.astimezone(timezone.utc)
            except (ValueError, TypeError):
                raise HTTPException(503, "隔离时钟配置无效") from None
        return now()

    def quote(self, action):
        if action == "manual":
            return 0
        fee = self.fixture().get("feeCents", 0)
        if type(fee) is not int or fee < 0:
            raise HTTPException(503, "离线渠道报价无效")
        return fee

    @staticmethod
    def entry(db, key, account=None):
        r = db.execute("SELECT * FROM entry WHERE id=?", (str(key),)).fetchone()
        if not r:
            raise HTTPException(404, "排期不存在")
        if account is not None and r["account"] != str(account):
            raise HTTPException(403, "不属于当前账号的排期")
        return r

    def decision(self, db, e, kind, detail):
        db.execute(
            "INSERT INTO decision(entry,kind,at,detail) VALUES(?,?,?,?)",
            (e, kind, stamp(self.clock()), detail),
        )

    def view(self, db, e):
        receipt, conflict = effect_recovery.stored_effect(db, e)
        package = db.execute(
            "SELECT delivery,digest FROM handoff WHERE entry=?", (e["id"],)
        ).fetchone()
        if package:
            package = dict(package)
            package["downloaded"] = int(bool(Deliveries(self.directory).archive_served_at(
                e["account"], package["delivery"], package["digest"]
            )))
        recovery = effect_recovery.status(db, e)
        stop = recovery["remoteStop"]
        waiting_for_cancel_receipt = bool(
            stop and stop["cancelRequestId"] and stop["channelAcknowledgement"] is None
        )
        if conflict:
            recovery["billing"].update(status="unconfirmed", actual=None, bill=None)
            recovery["adoption"] = None
        links = {}
        for link in db.execute(
            "SELECT original,replacement FROM schedule_replacement WHERE original=? OR replacement=?",
            (e["id"], e["id"]),
        ):
            if link["original"] == e["id"]:
                links["replacementScheduleId"] = link["replacement"]
            else:
                links["replacesScheduleId"] = link["original"]
        descriptor = json.loads(e["descriptor"])
        descriptor.pop("wechatAppId", None)
        return {
            **descriptor,
            **recovery,
            **links,
            "manualPackage": package,
            "scheduleId": e["id"],
            "operationId": e["operation"],
            "state": "record_pending" if conflict else e["state"],
            "reason": effect_recovery.RECEIPT_MISMATCH if conflict else e["reason"],
            "writeBarrier": conflict or waiting_for_cancel_receipt or e["state"] in ("dispatching", "unknown", "record_pending")
            or (
                recovery["billing"]["status"] == "unconfirmed"
                and recovery["billing"]["quote"] > 0
            ),
            "receipt": receipt,
            "decisions": [
                dict(r)
                for r in db.execute(
                    "SELECT kind,at,detail FROM decision WHERE entry=? ORDER BY seq",
                    (e["id"],),
                )
            ],
        }

    def binding(self, account, generation, action, *, permission="publish"):
        if action == "manual":
            with manual_target(self.directory, account) as info:
                if info["bindingGeneration"] != generation:
                    raise HTTPException(409, "目标账号已改绑，原排期暂停")
                return info
        info = self.directory.get(account)
        if info["bindingGeneration"] != generation:
            raise HTTPException(409, "目标账号已改绑，原排期暂停")
        if not offline_enabled():
            raise HTTPException(409, "模拟渠道未启用，请使用人工交付")
        context = self.directory.resolve(account, generation, permission)
        with self.directory.db() as db:
            grant_key = self.directory._row(db, account)["grant_id"]
        grant = self.directory._grants().get(grant_key, {})
        if grant.get("expires", 0) <= self.clock().timestamp():
            raise HTTPException(409, "绑定授权已届满")
        if context.mode != "simulation":
            raise HTTPException(403, "该排期仅可使用专属离线绑定")
        try:
            expires_at = stamp(datetime.fromtimestamp(grant["expires"], timezone.utc))
        except (KeyError, OSError, OverflowError, TypeError, ValueError):
            expires_at = None
        return {**info, "grantExpiresAt": expires_at}

    def channel_availability(self, db, account, *, fixture):
        """Show admission for the selected binding, with current execution barriers separately."""
        unavailable = {
            "available": False, "executionBlock": None, "grantExpiresAt": None,
        }
        if not fixture:
            return {**unavailable, "reason": "当前排期支持人工交付。平台渠道排期仍需专属离线演练绑定。"}
        account_id = account["accountId"]
        try:
            self.authority.require_new(account_id)
            binding = self.binding(account_id, account["bindingGeneration"], "publish")
        except HTTPException as exc:
            return {**unavailable, "reason": str(exc.detail)}
        except (KeyError, TypeError, ValueError):
            return {**unavailable, "reason": "当前绑定授权不可读取，请先核对经营账号。"}
        block = None
        if effect_recovery.target_write_barrier(
            db, binding["platform"], account_id, binding["subject"],
        ):
            block = "同一目标有待核查操作。请先在日历核查原操作。"
        else:
            try:
                self.authority.require_settled_legacy(account_id, binding["platform"])
            except HTTPException as exc:
                block = str(exc.detail)
        return {
            "available": True, "reason": "当前绑定可保存离线模拟排期，执行时仍需通过审批、预算和授权检查。",
            "executionBlock": block, "grantExpiresAt": binding.get("grantExpiresAt"),
        }

    def budget(self, db, account, work, fee, cap, operation=None):
        if fee > cap:
            raise HTTPException(409, "当前操作报价超出本次准许上限")
        path = self.directory.root / "signals.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as b:
            reservation = b.execute(
                "SELECT id,cents FROM allocation_reservation WHERE account=? AND work=?",
                (account, work),
            ).fetchone()
            if not reservation:
                raise HTTPException(409, "原工作缺少有效预算预留")
            production, unknown = b.execute(
                """SELECT COALESCE(SUM(q.fee_cents),0),
                COALESCE(SUM(CASE WHEN q.fee_cents IS NULL AND q.fee_status IN ('unknown','pending','unreported') THEN 1 ELSE 0 END),0)
                FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt JOIN work_run r ON r.id=a.run
                WHERE r.account=? AND r.work=?""",
                (account, work),
            ).fetchone()
        spent = db.execute(
            """SELECT COALESCE(SUM(fee),0) FROM entry WHERE account=? AND work=?
                AND state IN ('dispatching','unknown','record_pending','draft','accepted','published')
                AND operation!=?""",
            (account, work, operation or ""),
        ).fetchone()[0]
        if fee and unknown:
            raise HTTPException(409, "原工作存在未核定费用，暂停新增计费动作")
        if production + spent + fee > reservation[1]:
            raise HTTPException(409, "工作剩余预算不足")
        return reservation[0]

    def delivery_preferences(self, account):
        with readonly(self.directory.root / "accounts.sqlite3") as db:
            if not has_table(db, "package_head"):
                return {}
            row = db.execute("""
                SELECT h.active version,json_extract(v.body,'$.deliveryMode') deliveryMode,
                       json_extract(v.body,'$.feedbackMode') feedbackMode
                FROM package_head h JOIN package_version v ON v.account=h.account AND v.version=h.active
                WHERE h.account=? AND h.active>0""", (account,)).fetchone()
            return dict(row) if row else {}

    def work_briefs(self, account):
        """Only join the selected account's allocated work, never by campaign title."""
        with readonly(self.directory.root / "signals.sqlite3") as db:
            if not all(has_table(db, table) for table in ("campaign", "work_ref", "allocation_work")):
                return {}
            return {row["work"]: {"campaignId": row["campaign"], "briefRevision": row["brief_version"]}
                    for row in db.execute("""
                      SELECT w.id work,w.campaign,c.brief_version FROM work_ref w
                      JOIN allocation_work a ON a.id=w.id AND a.account=?
                      JOIN campaign c ON c.id=w.campaign
                    """, (account,))}

    @staticmethod
    def brief_changed(descriptor, latest):
        return ("briefRevision" in descriptor and (not latest or
                any(descriptor.get(field) != latest.get(field) for field in ("campaignId", "briefRevision"))))

    def catalog(self, account):
        if not (self.directory.root / "signals.sqlite3").exists():
            return []
        with self.creatives.db() as db:
            rows = db.execute(
                """SELECT v.* FROM creative_version v WHERE account=?
                AND v.number=(SELECT MAX(w.number) FROM creative_version w WHERE w.work=v.work) ORDER BY v.rowid DESC""",
                (account,),
            ).fetchall()
            return [
                dict(
                    workId=r["work"],
                    versionId=r["id"],
                    number=r["number"],
                    title=json.loads(r["body"])["title"],
                    reviewId=status["reviewId"],
                    **({"approvalScope": status["approvalScope"], "approvalScopeId": status["approvalScopeId"]}
                       if status.get("approvalScope") else {}),
                )
                for r in rows
                if (status := self.creatives.delivery_status(db, r))["eligible"]
            ]

    def create(self, account, plan):
        platform = self.directory.get(account)["platform"]
        with running_writer(self.directory.root), self.authority.gate(platform, blocking=True):
            return self._create(account, plan)

    def queue_wechat_draft(self, account, preparation_id, request):
        from .wechat_draft_preparations import WechatDraftPreparations

        with running_writer(self.directory.root), self.authority.gate("wechat-oa", blocking=True), self.db() as db:
            preparation = WechatDraftPreparations.owned(db, account, preparation_id)
            plan = Plan(
                **request.model_dump(), action="draft", generation=preparation["generation"],
                workId=preparation["workId"], versionId=preparation["versionId"], reviewId=preparation["reviewId"],
            )
            return self._create(account, plan, connection=db, live_preparation=str(preparation_id))

    def _create(self, account, plan, *, connection=None, replaces=None, live_preparation=None):
        if live_preparation is None and offline_enabled() and plan.action != "manual":
            from . import channel_rehearsal
            if channel_rehearsal.enabled(self.directory):
                platform = self.directory.get(account)["platform"]
                if ((plan.action == "draft" and platform not in {"toutiao", "wechat-oa"})
                        or (plan.action != "draft" and platform == "wechat-oa")):
                    raise HTTPException(422, "本渠道不支持该演练动作，请核对渠道能力")
        d = plan.model_dump(mode="json")
        if live_preparation is not None:
            d["wechatDraftPreparationId"] = live_preparation
        for field in ("dueAt", "onTimeUntil", "expiresAt"):
            d[field] = stamp(getattr(plan, field))
        if not d["dueAt"] <= d["onTimeUntil"] <= d["expiresAt"]:
            raise HTTPException(422, "请按到期、正常窗口末端、最晚执行时间排序")
        if d["fault"] and (not offline_enabled() or d["action"] == "manual"):
            raise HTTPException(403, "故障注入仅限受控渠道")
        signature = sha256(encode(d).encode()).hexdigest()
        with (self.db() if connection is None else nullcontext(connection)) as db:
            alias = db.execute(
                "SELECT signature,entry FROM intent_alias WHERE account=? AND intent=?",
                (account, d["intentId"]),
            ).fetchone()
            if alias:
                if replaces is not None or alias["signature"] != signature:
                    raise HTTPException(409, "同一排期意图的内容不同")
                return self.view(db, self.entry(db, alias["entry"], account))
            seen = db.execute(
                "SELECT * FROM entry WHERE account=? AND intent=?",
                (account, d["intentId"]),
            ).fetchone()
            if seen:
                if replaces is not None or seen["signature"] != signature:
                    raise HTTPException(409, "同一排期意图的内容不同")
                return self.view(db, seen)
            self.require_calendar_writer()
            # A second tab can allocate a different command UUID to the same intended effect.
            for existing in db.execute(
                """SELECT * FROM entry WHERE account=? AND work=? AND due=?
                AND state NOT IN ('superseded','withdrawn') AND id!=?""",
                (account, d["workId"], d["dueAt"], replaces["id"] if replaces is not None else ""),
            ):
                saved = json.loads(existing["descriptor"])
                if (saved.get("wechatDraftPreparationId") == live_preparation
                        and all(d[k] == saved[k] for k in ("versionId", "generation", "action"))):
                    if replaces is not None or any(d[k] != saved[k] for k in d if k != "intentId"):
                        raise HTTPException(
                            409, "同一目标、版本、动作和到期时间已有不同排期"
                        )
                    db.execute(
                        "INSERT INTO intent_alias VALUES(?,?,?,?)",
                        (account, d["intentId"], signature, existing["id"]),
                    )
                    return self.view(db, existing)
            epoch = self.authority.require_new(account) if d["action"] != "manual" else None
            live_fields = {}
            if live_preparation is None:
                info = self.binding(account, d["generation"], d["action"])
                pkg = self.creatives.approved_package(
                    account, d["workId"], d["versionId"], d["reviewId"]
                )
                fee = self.quote(d["action"])
            else:
                from .wechat_draft_preparations import WechatDraftPreparations

                if db.execute(
                    """SELECT 1 FROM entry WHERE account=? AND id!=?
                       AND state NOT IN ('superseded','withdrawn','missed')
                       AND json_extract(descriptor,'$.wechatDraftPreparationId')=?""",
                    (account, replaces["id"] if replaces is not None else "", live_preparation),
                ).fetchone():
                    raise HTTPException(409, "该准备记录已有排期，请从原排期查看或改期。")
                preparations = WechatDraftPreparations(self)
                prepared = preparations.owned(db, account, live_preparation)
                if any(prepared[k] != d[k] for k in ("generation", "workId", "versionId", "reviewId")):
                    raise HTTPException(409, "原草稿准备的版本、审批或绑定代次已变化。")
                binding, pkg = preparations.validate_for_schedule(account, prepared, db=db,
                                                                  preparation_id=live_preparation)
                info = {"subject": binding.subject, "platform": binding.platform}
                live_fields = {k: prepared[k] for k in ("wechatAppId", "draftContentSha256")}
                # Check the operator's maximum authorization without attributing a provider charge.
                fee = d["maxFeeCents"]
            reserve = self.budget(db, account, d["workId"], fee, d["maxFeeCents"])
            descriptor = {
                **d,
                **live_fields,
                **self.work_briefs(account).get(d["workId"], {}),
                "accountId": account,
                "subject": info["subject"],
                "platform": info["platform"],
                "title": pkg["title"],
                **({"approvalScope": pkg["approvalScope"], "approvalScopeId": pkg["approvalScopeId"]}
                   if pkg.get("approvalScope") else {}),
                "mode": "live" if live_preparation is not None else "manual" if d["action"] == "manual" else "simulation",
                "authorityEpoch": epoch,
                "reservationId": reserve,
                "files": [
                    {k: f[k] for k in ("key", "name", "mime", "sha256", "url")}
                    for f in pkg["files"]
                ],
            }
            if (plan.confirmedBriefRevision is not None
                    and descriptor.get("briefRevision") != plan.confirmedBriefRevision):
                raise HTTPException(409, "简报已再次变化，请重新核对活动和排期")
            if replaces is not None:
                prior = json.loads(replaces["descriptor"])
                match_manifest(prior, pkg)
                if self.brief_changed(prior, descriptor) and (
                    plan.confirmedBriefRevision is None or prior.get("campaignId") != descriptor.get("campaignId")
                ):
                    raise HTTPException(409, "请先核对原活动的新简报版本后改期")
                if any(descriptor[k] != prior[k] for k in (
                    "subject", "platform", "authorityEpoch", "reservationId", "files"
                )):
                    raise HTTPException(409, "原目标、写权、预算预留或已审文件已变化，请重新安排")
                if any(prior.get(k) != value for k, value in live_fields.items()):
                    raise HTTPException(409, "原草稿准备的绑定或内容已变化。")
            # Identical intents always produce the same business request, including after a crash between the two stores.
            identifier = sha256(encode([account, d["intentId"]]).encode()).hexdigest()
            descriptor["requestId"] = identifier
            if replaces is not None:
                stop = {
                    **schedule_scope(replaces), "state": "superseded", "replacement": identifier[:32],
                    "replacementIntent": d["intentId"], "dueAt": d["dueAt"],
                    "onTimeUntil": d["onTimeUntil"], "expiresAt": d["expiresAt"],
                }
                self.commit_shared_draft_stop(replaces, stop)
            try:
                op, _ = self.ops.create(info["platform"], descriptor, identifier)
            except OperationConflict:
                raise HTTPException(409, "同一排期意图的内容不同") from None
            db.execute(
                """INSERT INTO entry(id,intent,account,work,platform,subject,operation,state,due,ontime,expires,signature,descriptor)
                VALUES(?,?,?,?,?,?,?,'scheduled',?,?,?,?,?)""",
                (
                    identifier[:32],
                    d["intentId"],
                    account,
                    d["workId"],
                    info["platform"],
                    info["subject"],
                    op["operation_id"],
                    d["dueAt"],
                    d["onTimeUntil"],
                    d["expiresAt"],
                    signature,
                    encode(descriptor),
                ),
            )
            self.decision(
                db, identifier[:32], "scheduled", "已固定版本、审批、目标和预算上限"
            )
            if live_preparation is not None:
                reason = ("公众号草稿排期已保存，等待执行时间" if self.draft_writer is not None
                          else "公众号草稿排期已保存，等待渠道执行适配")
                db.execute("UPDATE entry SET reason=? WHERE id=?", (reason, identifier[:32]))
            if replaces is not None:
                previous = replaces["id"]
                db.execute(
                    "INSERT INTO schedule_replacement(original,replacement) VALUES(?,?)",
                    (previous, identifier[:32]),
                )
                db.execute(
                    "UPDATE entry SET state='superseded',reason='已改期，按新时间窗执行' WHERE id=?",
                    (previous,),
                )
                self.decision(db, previous, "superseded", "原排期停止执行")
                self.decision(db, identifier[:32], "rescheduled", "沿用原作品版本、审批、目标和预算上限")
                calendar_stop_journal.register(self.directory.root, stop)
            return self.view(db, self.entry(db, identifier[:32]))

    def require_unsubmitted(self, db, entry, *, retry=False):
        if entry["state"] not in ("scheduled", "paused") and not (retry and entry["state"] == "superseded"):
            raise HTTPException(409, "当前状态无法调整，请查看原排期与操作记录")
        if self.draft_handoff is not None and self.shared_draft_admitted(entry, json.loads(entry["descriptor"])):
            raise HTTPException(409, "共享账本已有原草稿提交，请先检查到期并核查原操作。")
        try:
            prepared = self.ops.get(entry["operation"])["state"] == "prepared"
        except (OSError, ValueError, KeyError):
            raise HTTPException(409, "无法确认原操作尚未发出，请核查原操作") from None
        if not prepared or db.execute(
            "SELECT 1 FROM handoff WHERE entry=? UNION ALL SELECT 1 FROM effect WHERE operation=?",
            (entry["id"], entry["operation"]),
        ).fetchone():
            raise HTTPException(409, "无法确认原操作尚未发出，请核查原操作")

    def reschedule(self, key, account, change):
        platform = self.operation_platform(key, account)
        with running_writer(self.directory.root), self.authority.gate(platform, blocking=True), self.db() as db:
            entry = self.entry(db, key, account)
            dates = (stamp(change.dueAt), stamp(change.onTimeUntil), stamp(change.expiresAt))
            link = db.execute(
                "SELECT replacement FROM schedule_replacement WHERE original=?", (key,)
            ).fetchone()
            if link:
                replacement = self.entry(db, link["replacement"], account)
                if str(change.intentId) == replacement["intent"] and dates == (
                    replacement["due"], replacement["ontime"], replacement["expires"]
                ):
                    return self.view(db, replacement)
                raise HTTPException(409, "原排期已改期，请查看新排期")
            self.require_calendar_writer()
            stop = calendar_stop_journal.lookup(self.directory.root, schedule_scope(entry))
            shared_stop = self.shared_draft_suppression(entry)
            if stop and shared_stop and stop != shared_stop:
                raise HTTPException(409, "独立日志与共享账本的停发记录不同，请核查原排期。")
            stop = shared_stop or stop
            if stop and (str(change.intentId), *dates) != tuple(
                stop[field] for field in ("replacementIntent", "dueAt", "onTimeUntil", "expiresAt")
            ):
                raise HTTPException(409, "原排期已有不同的停发决定")
            self.require_unsubmitted(db, entry, retry=stop is not None)
            if dates == (entry["due"], entry["ontime"], entry["expires"]):
                raise HTTPException(422, "请选择不同的排期时间窗")
            if change.dueAt <= self.clock():
                raise HTTPException(422, "改期后的到期时间须晚于当前时间")
            descriptor = json.loads(entry["descriptor"])
            plan = Plan.model_validate({**descriptor, **change.model_dump()})
            return self._create(account, plan, connection=db, replaces=entry,
                                live_preparation=descriptor.get("wechatDraftPreparationId"))

    def withdraw(self, key, account):
        platform = self.operation_platform(key, account)
        with running_writer(self.directory.root), self.authority.gate(platform, blocking=True), self.db() as db:
            entry = self.entry(db, key, account)
            if entry["state"] == "withdrawn":
                return self.view(db, entry)
            self.require_calendar_writer()
            self.require_unsubmitted(db, entry)
            stop = {
                **schedule_scope(entry), "state": "withdrawn",
                **dict.fromkeys(calendar_stop_journal.REPLACEMENT),
            }
            self.commit_shared_draft_stop(entry, stop)
            db.execute(
                "UPDATE entry SET state='withdrawn',reason='已撤回，排期停止执行' WHERE id=?",
                (key,),
            )
            self.decision(db, key, "withdrawn", "撤回未发排期，保留原操作记录")
            calendar_stop_journal.register(self.directory.root, stop)
            return self.view(db, self.entry(db, key, account))

    def blocked(self, db, e):
        return effect_recovery.target_write_barrier(db, e["platform"], e["account"], e["subject"], e["id"])

    def draft_write_configured(self):
        return self.draft_writer is not None and type(self.draft_quote) is int and self.draft_quote >= 0

    def validate(self, db, e):
        d = json.loads(e["descriptor"])
        if d.get("approvalScope"):
            # The creative receipt covers a combination, never a platform action.
            # Verify the separate operator intent before looking up a writer or fee.
            original = {k: d[k] for k in (*Plan.model_fields, "wechatDraftPreparationId") if k in d}
            if (sha256(encode(original).encode()).hexdigest() != e["signature"]
                    or d.get("accountId") != e["account"] or d.get("workId") != e["work"]
                    or d.get("platform") != e["platform"] or d.get("subject") != e["subject"]
                    or d.get("intentId") != e["intent"] or d.get("dueAt") != e["due"]
                    or d.get("onTimeUntil") != e["ontime"] or d.get("expiresAt") != e["expires"]):
                raise HTTPException(409, "原排期意图与本次动作、时间窗或目标不一致，请重新准备")
        if "briefRevision" in d and self.brief_changed(d, self.work_briefs(e["account"]).get(e["work"])):
            raise HTTPException(409, "活动简报已变化，请核对新目标与时段，改期或撤回原排期")
        if d.get("mode") == "live":
            self.live_draft_payload(db, e, d)
            fee = self.draft_quote
            if self.budget(db, e["account"], e["work"], fee, d["maxFeeCents"], e["operation"]) != d["reservationId"]:
                raise HTTPException(409, "原工作预算预留已替换")
            return {**d, "operationId": e["operation"], "feeCents": fee}
        if d["action"] != "manual":
            self.authority.require_new(e["account"], d.get("authorityEpoch", 0))
            self.authority.require_settled_legacy(e["account"], e["platform"])
        target = self.binding(e["account"], d["generation"], d["action"])
        if d["action"] == "manual" and (
            target["platform"] != e["platform"] or target["subject"] != e["subject"]
            or d["platform"] != e["platform"] or d["subject"] != e["subject"] or d["accountId"] != e["account"]
        ):
            raise HTTPException(409, "人工排期的原账号或平台已变化，请重新安排")
        pkg = self.creatives.approved_package(
            e["account"], e["work"], d["versionId"], d["reviewId"]
        )
        match_manifest(d, pkg)
        fee = self.quote(d["action"])
        if (
            self.budget(
                db, e["account"], e["work"], fee, d["maxFeeCents"], e["operation"]
            )
            != d["reservationId"]
        ):
            raise HTTPException(409, "原工作预算预留已替换")
        return {**d, "operationId": e["operation"], "feeCents": fee}

    def live_draft_payload(self, db, entry, descriptor):
        from .wechat_draft_preparations import WechatDraftPreparations

        preparation_id = descriptor.get("wechatDraftPreparationId")
        if (preparation_id is None or descriptor.get("platform") != "wechat-oa"
            or descriptor.get("action") != "draft"):
            raise HTTPException(409, "该渠道尚无已启用的执行适配。")
        self.authority.require_new(entry["account"], descriptor.get("authorityEpoch", 0))
        self.authority.require_settled_legacy(entry["account"], entry["platform"])
        preparations = WechatDraftPreparations(self)
        prepared = preparations.owned(db, entry["account"], preparation_id)
        _, package = preparations.validate_for_schedule(entry["account"], prepared, db=db,
                                                        preparation_id=preparation_id)
        if (any(prepared[k] != descriptor[k] for k in (
            "generation", "workId", "versionId", "reviewId", "wechatAppId", "draftContentSha256", "subject",
        )) or [(f["key"], f["sha256"]) for f in package["files"]]
                != [(f["key"], f["sha256"]) for f in descriptor["files"]]):
            raise HTTPException(409, "原排期与草稿准备记录不一致。")
        match_manifest(descriptor, package)
        if not self.draft_write_configured():
            raise HTTPException(409, "真实渠道排期尚无已启用的执行适配，可继续核查原操作。")
        from .wechat_draft_writer import DraftNotSent, validate_draft_media

        try:
            validate_draft_media(prepared["payload"])
        except DraftNotSent as error:
            raise HTTPException(409, str(error)) from None
        proof = (preparations.media_proof(prepared, package)
                 if getattr(self.draft_writer, "media_verifier", None) is not None else None)
        return prepared["payload"], proof

    def operation_platform(self, key, account):
        with readonly(self.root / "calendar.sqlite3") as db:
            if db is None:
                raise HTTPException(404, "排期不存在")
            return self.entry(db, key, account)["platform"]

    def tick(self, key, account=None, *, stopping=None):
        platform = self.operation_platform(key, account)
        with running_writer(self.directory.root), ExitStack() as active:
            try:
                active.enter_context(self.authority.gate(platform, blocking=stopping is None))
            except HTTPException as error:
                if stopping is None or error.status_code != 409:
                    raise
                return
            if stopping is not None and stopping.is_set():
                return
            self.require_calendar_writer()
            return self._tick(key, account, scheduled_only=stopping is not None)

    def _tick(self, key, account, *, scheduled_only=False):
        if self.draft_handoff is not None:
            recovered = self.project_shared_draft(key, account)
            if recovered is not None:
                return recovered
        with ExitStack() as active:
            with self.db() as db:
                e = self.entry(db, key, account)
                if scheduled_only and e["state"] != "scheduled":
                    return
                if e["state"] not in ("scheduled", "paused"):
                    self.decision(db, e["id"], "duplicate", "已有操作，未重复发出")
                    return self.view(db, e)
                try:
                    stop = calendar_stop_journal.lookup(self.directory.root, schedule_scope(e))
                except HTTPException as err:
                    db.execute("UPDATE entry SET state='paused',reason=? WHERE id=?", (str(err.detail), key))
                    self.decision(db, key, "paused", str(err.detail))
                    return self.view(db, self.entry(db, key))
                if stop:
                    apply_recovery_stop(db, e, stop, stamp(self.clock()))
                    return self.view(db, self.entry(db, key))
                if recovery_review_required(db, key):
                    return self.view(db, e)
                time = stamp(self.clock())
                if time < e["due"]:
                    self.decision(db, e["id"], "early", "未到执行时间")
                    return self.view(db, e)
                if time > e["expires"]:
                    db.execute(
                        "UPDATE entry SET state='missed',reason='已错过最晚窗口' WHERE id=?",
                        (key,),
                    )
                    self.decision(db, key, "missed", "超出原允许窗口，未补发")
                    return self.view(db, self.entry(db, key))
                try:
                    barrier = self.blocked(db, e)
                    if barrier:
                        raise HTTPException(409, "同一绑定有待核查操作")
                    d = self.validate(db, e)
                except HTTPException as err:
                    db.execute(
                        "UPDATE entry SET state='paused',reason=? WHERE id=?",
                        (str(err.detail), key),
                    )
                    self.decision(db, key, "paused", str(err.detail))
                    return self.view(db, self.entry(db, key))
                self.decision(
                    db,
                    key,
                    "late" if time > e["ontime"] else "due",
                    "在原准许窗口内执行",
                )
                if d["action"] == "manual":
                    pkg = Deliveries(self.directory).create(
                        e["account"],
                        e["work"],
                        ExportRequest(
                            commandId=uuid5(
                                NAMESPACE_URL, "manual-schedule:" + e["operation"]
                            ),
                            accountId=e["account"],
                            versionId=d["versionId"],
                            reviewId=d["reviewId"],
                        ),
                        scheduled_target=d,
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO handoff(entry,delivery,digest) VALUES(?,?,?)",
                        (key, pkg["deliveryId"], pkg["archiveSha256"]),
                    )
                    db.execute(
                        "UPDATE entry SET state='awaiting_handoff',reason='等待人工实际领取及确认' WHERE id=?",
                        (key,),
                    )
                    return self.view(db, self.entry(db, key))
                operation = d["operationId"]
                acquired = active.enter_context(self.ops.execution(operation))
                effect_recovery.reserve(db, d)
                db.execute(
                    "UPDATE entry SET state='dispatching',fee=?,reason='等待渠道回执' WHERE id=?",
                    (d["feeCents"], key),
                )
            if acquired:
                try:
                    with self.db() as db:
                        current = self.entry(db, key)
                        if stamp(self.clock()) > current["expires"]:
                            raise HTTPException(
                                409, "原操作在实际发出前已超出最晚执行时间"
                            )
                        d = self.validate(db, current)
                        live_payload = (
                            self.live_draft_payload(db, current, d) if d.get("mode") == "live" else None
                        )
                        db.execute(
                            "UPDATE entry SET fee=? WHERE id=?", (d["feeCents"], key)
                        )
                except HTTPException as error:
                    self.ops.mark_failed(operation, str(error.detail))
                    return self.mark(key, "not_sent", str(error.detail))
                if live_payload is not None:
                    return self.submit_live_draft(key, account, d, *live_payload)
                if d["fault"] == "before_send":
                    self.ops.mark_failed(operation, "受控故障：发出前中断，下游未接收")
                    return self.mark(
                        key, "not_sent", "受控故障在发出前发生，下游提交 0 次"
                    )
                from .recovery_fence import before_dispatch

                try:
                    before_dispatch(self.directory.root, "scheduled", d["requestId"], d)
                except HTTPException as error:
                    message = str(error.detail)
                    if error.status_code in (423, 503):
                        return self.pause_unsubmitted(key, operation, message)
                    self.ops.mark_unknown(operation, message)
                    return self.mark(key, "unknown", message)
                try:
                    receipt = self.channel.send(d)
                except ReceiptUnavailable:
                    self.ops.mark_unknown(operation, "模拟受理后连接中断")
                    return self.mark(key, "unknown", "受理后失联，核查原请求")
                try:
                    validate_receipt(current, operation, receipt)
                except ValueError as error:
                    self.ops.mark_unknown(operation, str(error))
                    return self.mark(key, "unknown", str(error))
                self.ops.remote_succeeded(operation, receipt)
                if d["fault"] == "after_receipt":

                    def interrupted_write(_operation, _receipt):
                        raise OSError("离线演练，原回执写入后本地落账中断")

                    self.ops.record_local(operation, interrupted_write)
                    return self.mark(
                        key, "record_pending", "远端回执已落盘，本地交付记录待补"
                    )
        return self.reconcile(key, account)

    def shared_draft_descriptor(self, entry, descriptor=None):
        if self.draft_handoff is None:
            return None
        if descriptor is None:
            descriptor = json.loads(entry["descriptor"])
        if (descriptor.get("platform"), descriptor.get("mode"), descriptor.get("action")) == ("wechat-oa", "live", "draft"):
            return {**descriptor, "operationId": entry["operation"]}
        return None

    def shared_draft_admitted(self, entry, descriptor):
        scoped = self.shared_draft_descriptor(entry, descriptor)
        if scoped is None:
            return False
        try:
            return self.draft_handoff.admitted(scoped)
        except HandoffPending:
            raise HTTPException(503, "共享原草稿写权无法核对，请稍后检查到期。") from None

    def shared_draft_suppression(self, entry):
        scoped = self.shared_draft_descriptor(entry)
        if scoped is None:
            return None
        try:
            return self.draft_handoff.suppression(scoped)
        except HandoffPending:
            raise HTTPException(503, "共享原草稿停发状态无法核对，请稍后重试。") from None

    def commit_shared_draft_stop(self, entry, stop):
        scoped = self.shared_draft_descriptor(entry)
        if scoped is None:
            return
        try:
            applied = self.draft_handoff.suppress(scoped, stop)
        except HandoffPending:
            raise HTTPException(503, "共享停发结果未确认，请以相同排期决定重试。") from None
        if not applied:
            raise HTTPException(409, "共享账本已有原提交或另一停发决定，请检查原排期。")

    @staticmethod
    def project_shared_fee(db, entry, descriptor, fee):
        if fee is None:
            return
        operation = entry["operation"]
        existing = db.execute(
            "SELECT request,quote,status,actual,bill FROM charge_obligation WHERE operation=?", (operation,),
        ).fetchone()
        if existing is None:
            effect_recovery.reserve(db, {**descriptor, "operationId": operation, "feeCents": fee})
        elif existing["request"] != descriptor["requestId"]:
            raise HTTPException(409, "本地费用预留属于另一请求，请核查原操作。")
        elif existing["quote"] != fee:
            if existing["status"] != "unconfirmed" or existing["actual"] is not None or existing["bill"] is not None:
                raise HTTPException(409, "已核费用与共享原操作不同，请核查原账单。")
            db.execute("UPDATE charge_obligation SET quote=? WHERE operation=?", (fee, operation))
        db.execute("UPDATE entry SET fee=? WHERE id=?", (fee, entry["id"]))

    def recover_shared_fee(self, entry, descriptor):
        if self.draft_handoff is not None:
            fee = self.draft_handoff.fee_quote({**descriptor, "operationId": entry["operation"]})
            if fee is not None:
                with self.db() as db:
                    self.project_shared_fee(db, entry, descriptor, fee)

    def project_shared_draft(self, key, account):
        """Restore a committed shared stop or send barrier on an older calendar copy."""
        states = ("scheduled", "paused", "missed")
        with readonly(self.root / "calendar.sqlite3") as db:
            original = self.entry(db, key, account)
        if original["state"] not in (*states, "unknown"):
            return None
        descriptor = json.loads(original["descriptor"])
        stop = self.shared_draft_suppression(original)
        if stop is None and (original["state"] not in states or not self.shared_draft_admitted(original, descriptor)):
            return None
        operation = original["operation"]
        fee = None
        if stop is None:
            try:
                fee = self.draft_handoff.fee_quote({**descriptor, "operationId": operation})
            except HandoffPending:
                raise HTTPException(503, "共享原草稿费用预留无法核对，请稍后重试。") from None

        with self.db() as db:
            current = self.entry(db, key, account)
            if current["state"] not in (*states, "unknown"):
                return self.view(db, current)
            if current["operation"] != operation or current["descriptor"] != original["descriptor"]:
                raise HTTPException(409, "原草稿排期已变更，请刷新后核查。")
            op = self.ops.get(operation)
            if stop is not None:
                if op["payload"] != descriptor or op["state"] not in ("prepared", "unknown", "failed"):
                    raise HTTPException(409, "本地草稿原操作与共享停发记录无法对应。")
                if any(stop.get(field) != value for field, value in schedule_scope(current).items()):
                    raise HTTPException(409, "共享停发记录与原排期不匹配。")
                if stop.get("state") not in ("withdrawn", "superseded"):
                    raise HTTPException(409, "共享原草稿停发记录不可用。")
                reason = ("共享账本已撤回原排期。" if stop["state"] == "withdrawn"
                          else "共享账本已停止原排期。此副本尚无替代排期，请核对原改期决定。")
                if op["state"] == "unknown":
                    self.ops.mark_failed(operation, reason)
                    effect_recovery.no_send(db, operation)
                db.execute("UPDATE entry SET state=?,reason=? WHERE id=?", (stop["state"], reason, key))
                self.decision(db, key, stop["state"], reason)
                return self.view(db, self.entry(db, key))
            if op["payload"] != descriptor or op["state"] not in ("prepared", "unknown"):
                raise HTTPException(409, "本地草稿原操作与共享记录无法对应。")
            self.project_shared_fee(db, current, descriptor, fee)
            with self.ops.execution(operation) as acquired:
                if not acquired and op["state"] != "unknown":
                    raise HTTPException(409, "原操作正在执行，请稍后核查。")
                self.ops.mark_unknown(operation, WECHAT_DRAFT_EVIDENCE)
            db.execute(
                "UPDATE entry SET state='unknown',reason=? WHERE id=?",
                (WECHAT_DRAFT_EVIDENCE, key),
            )
            self.decision(db, key, "unknown", "共享账本已登记原草稿提交，保持写屏障")
            return self.view(db, self.entry(db, key))

    def submit_live_draft(self, key, account, descriptor, payload, media_proof=None):
        from .recovery_fence import before_dispatch
        from .wechat_draft_writer import DraftNotSent, DraftOutcomeUnknown

        operation = descriptor["operationId"]
        handoff_generation = None
        shared_descriptor = None

        def check_original_scope():
            with self.db() as db:
                current = self.entry(db, key, account)
                if stamp(self.clock()) > current["expires"]:
                    raise DraftNotSent("原公众号草稿已错过最晚执行时间。")
                try:
                    admitted = self.validate(db, current)
                except HTTPException as error:
                    raise DraftNotSent(str(error.detail)) from None
                if admitted["feeCents"] != descriptor["feeCents"]:
                    raise DraftNotSent("原草稿费用预留已变化，请重新核验。")
            return current["descriptor"]

        def before_submit():
            nonlocal handoff_generation, shared_descriptor
            stored = check_original_scope()
            try:
                before_dispatch(self.directory.root, "scheduled", descriptor["requestId"], descriptor)
            except HTTPException as error:
                if error.status_code in (423, 503):
                    raise _DispatchPaused(str(error.detail)) from None
                raise
            if self.draft_handoff is not None:
                shared_descriptor = {**json.loads(stored), "operationId": operation}
                handoff_generation = self.draft_handoff.reserve(shared_descriptor, descriptor["feeCents"])
                check_original_scope()

        try:
            if media_proof is None:
                media_id = self.draft_writer(descriptor, payload, before_submit)
            else:
                media_id = self.draft_writer(descriptor, payload, before_submit, media_proof=media_proof)
        except _DispatchPaused as error:
            return self.pause_unsubmitted(key, operation, str(error))
        except DraftNotSent as error:
            if handoff_generation is not None:
                message = "共享账本已登记原公众号提交，保持写屏障并核查原操作。"
                self.ops.mark_unknown(operation, message)
                return self.mark(key, "unknown", message)
            self.ops.mark_failed(operation, str(error))
            return self.mark(key, "not_sent", str(error))
        except (DraftOutcomeUnknown, HandoffPending, HTTPException):
            message = "公众号原草稿创建结果待核查，保持写屏障。"
            self.ops.mark_unknown(operation, message)
            return self.mark(key, "unknown", message)
        acknowledgement = {
            "requestId": descriptor["requestId"], "channelReceiptId": media_id, "observedAt": stamp(self.clock()),
        }
        if self.draft_handoff is not None:
            try:
                self.draft_handoff.acknowledge(shared_descriptor, acknowledgement, handoff_generation)
            except HandoffPending:
                self.ops.mark_unknown(operation, WECHAT_DRAFT_EVIDENCE, publication_observation=acknowledgement)
                return self.mark(key, "unknown", WECHAT_DRAFT_EVIDENCE)
        self.ops.mark_unknown(operation, WECHAT_DRAFT_EVIDENCE, publication_observation=acknowledgement)
        return self.reconcile(key, account, handoff_generation=handoff_generation)

    def pause_unsubmitted(self, key, operation, message):
        with self.db() as db:
            db.execute(
                """DELETE FROM charge_obligation
                    WHERE operation=? AND status='unconfirmed' AND actual IS NULL AND bill IS NULL""",
                (operation,),
            )
            db.execute("UPDATE entry SET state='paused',fee=0,reason=? WHERE id=?", (message, key))
            self.decision(db, key, "paused", message)
            self.ops.release_unsubmitted(operation, message)
            return self.view(db, self.entry(db, key))

    def mark(self, key, state, message):
        with self.db() as db:
            return self.mark_entry(db, self.entry(db, key), state, message)

    def mark_entry(self, db, entry, state, message):
        operation = entry["operation"]
        if state == "not_sent":
            effect_recovery.no_send(db, operation)
        if not db.execute("SELECT 1 FROM effect WHERE operation=?", (operation,)).fetchone():
            key = entry["id"]
            db.execute("UPDATE entry SET state=?,reason=? WHERE id=?", (state, message, key))
            self.decision(db, key, state, message)
            entry = self.entry(db, key)
        return self.view(db, entry)

    def record(self, key, operation, receipt):
        with self.db() as db:
            return self.persist_receipt(db, key, operation, receipt)

    def persist_receipt(self, db, key, operation, receipt):
        e = self.entry(db, key)
        validate_receipt(e, operation, receipt)
        old = db.execute(
            "SELECT receipt FROM effect WHERE operation=?", (operation,)
        ).fetchone()
        if old and old[0] != encode(receipt):
            raise ValueError("原效果回执冲突")
        if not old:
            db.execute(
                "INSERT INTO effect VALUES(?,?,?)", (operation, key, encode(receipt))
            )
            db.execute(
                "UPDATE entry SET state=?,reason='' WHERE id=?",
                (receipt["effect"], key),
            )
            self.decision(db, key, "recorded", "原操作回执已登记")
        return {"operationId": operation, "effect": receipt["effect"]}

    def manual_archive(self, key, account):
        with self.db() as db:
            row = self.entry(db, key, account)
            if row["state"] not in ("awaiting_handoff", "manual_delivery"):
                raise HTTPException(409, "此排期没有可领取的人工包")
            read_only = self.recovery_read_only()
            if read_only and row["state"] == "awaiting_handoff":
                self.require_calendar_writer()
            if row["state"] == "awaiting_handoff":
                self.validate(db, row)
            h = db.execute(
                "SELECT delivery,digest FROM handoff WHERE entry=?", (key,)
            ).fetchone()

        def delivered(digest):
            with self.db() as db:
                if self.recovery_read_only():
                    return
                recorded = db.execute(
                    "UPDATE handoff SET downloaded=1 WHERE entry=? AND delivery=? AND digest=?",
                    (key, h["delivery"], digest),
                )
                if recorded.rowcount:
                    self.decision(db, key, "archive_served", "已传送固定版本人工包")

        return Deliveries(self.directory).download(
            account, h["delivery"], on_served=None if read_only else delivered
        )

    def handoff(self, key, account, body):
        with running_writer(self.directory.root), self.db() as db:
            row = self.entry(db, key, account)
            if row["state"] == "manual_delivery":
                previous = self.view(db, row)
                receipt = previous["receipt"]
                if receipt is None:
                    raise HTTPException(409, "原交接回执不可核对，请先核查原操作")
                if (body.actor.strip(), body.recipient.strip()) != (
                    receipt.get("actor"),
                    receipt.get("recipient"),
                ):
                    raise HTTPException(409, "原交接的记录人或接收人不同")
                return previous
            self.require_calendar_writer()
            if row["state"] != "awaiting_handoff":
                raise HTTPException(409, "此排期没有待交接的人工包")
            h = db.execute("SELECT delivery,digest FROM handoff WHERE entry=?", (key,)).fetchone()
            deliveries = Deliveries(self.directory)
            if not h or not deliveries.archive_served_at(account, h["delivery"], h["digest"]):
                raise HTTPException(409, "请先领取并核对实际 ZIP")
            declaration = ManualDeclaration(
                commandId=uuid5(NAMESPACE_URL, "handoff:" + row["operation"]),
                accountId=account,
                platform=row["platform"],
                action="handoff",
                actor=body.actor,
                recipient=body.recipient,
                on=self.clock().astimezone(BUSINESS_TIMEZONE).date(),
            )
            committed = deliveries.committed_handoff(account, h["delivery"], declaration)
            if committed:
                # The original declaration already committed. Recover only its calendar receipt.
                declaration = committed
                d = json.loads(row["descriptor"])
            else:
                d = self.validate(db, row)
                if self.blocked(db, row):
                    raise HTTPException(409, "目标绑定有待核查操作")
            delivery = deliveries.declare(account, h["delivery"], declaration)
            self.persist_receipt(
                db,
                key,
                row["operation"],
                {
                    "operationId": row["operation"],
                    "requestId": d["requestId"],
                    "accountId": account,
                    "bindingGeneration": d["generation"],
                    "subject": d["subject"],
                    "mode": "manual",
                    "effect": "manual_delivery",
                    "versionId": d["versionId"],
                    "workId": d["workId"],
                    "reviewId": d["reviewId"],
                    "filesSha256": sha256(encode(d["files"]).encode()).hexdigest(),
                    "platform": row["platform"],
                    "feeCents": 0,
                    "actor": declaration.actor.strip(),
                    "recipient": declaration.recipient.strip(),
                    "declaredOn": declaration.on.isoformat(),
                    "deliveryId": delivery["deliveryId"],
                    "archiveSha256": h["digest"],
                    "platformVerification": None,
                },
            )
            return self.view(db, self.entry(db, key))

    def reconcile(self, key, account=None, *, handoff_generation=None):
        with self.db() as db:
            e = self.entry(db, key, account)
            operation = e["operation"]
            mode = json.loads(e["descriptor"]).get("mode")
            cancel = db.execute(
                "SELECT request FROM cancellation_request WHERE operation=? AND receipt IS NULL",
                (operation,),
            ).fetchone() if mode == "simulation" else None
        if cancel:
            try:
                receipt = self.channel.stop_receipt(cancel[0])
                with self.db() as db:
                    self.record_cancel_receipt(db, key, operation, cancel[0], receipt)
            except (OSError, ValueError, sqlite3.Error):
                pass  # The original action can still be reconciled.
            except HTTPException as error:
                if error.status_code != 409:
                    raise
        with self.db() as db:
            e = self.entry(db, key, account)
            if effect_recovery.stored_effect(db, e)[1]:
                return self.view(db, e)
            if e["state"] not in (
                "unknown",
                "record_pending",
                "dispatching",
                "draft",
                "accepted",
                "published",
            ):
                return self.view(db, e)
        # Read the original operation without acquiring its file lock inside a calendar transaction.
        op = self.ops.get(operation)
        state = op["state"]
        if state in ("submitting", "failed", "prepared"):
            with self.db() as db:
                current = self.entry(db, key, account)
                if current["state"] not in ("dispatching", "unknown", "record_pending"):
                    return self.view(db, current)
                if state == "submitting":
                    return self.mark_entry(db, current, "dispatching", "原操作仍在执行")
                if state == "failed":
                    return self.mark_entry(db, current, "not_sent", op["message"])
                return self.mark_entry(db, current, "unknown", "尚无原渠道回执，未重新发出")
        if op["state"] == "success":
            return self.observe_callback(key, account)
        descriptor = json.loads(e["descriptor"])
        if "receipt" in op:
            try:
                validate_receipt(e, operation, op["receipt"])
                if descriptor.get("mode") == "live" and descriptor.get("action") == "draft":
                    if op["payload"] != descriptor:
                        raise ValueError(WECHAT_DRAFT_EVIDENCE)
                    validate_acknowledged_draft(descriptor, op.get("publicationObservation"), op["receipt"])
            except ValueError as error:
                if not self.recover_invalid_receipt(e, op["receipt"]):
                    return self.mark(key, "record_pending", str(error))
        else:
            if descriptor.get("mode") == "live" and descriptor.get("action") == "draft":
                return self.reconcile_live_draft(e, descriptor, account, handoff_generation)
            receipt = self.channel.read(operation) if descriptor.get("mode") == "simulation" else None
            if receipt is None:
                return self.mark(key, "unknown", "原渠道尚无可核回执，保持写屏障")
            try:
                validate_receipt(e, operation, receipt)
            except ValueError as error:
                return self.mark(key, "unknown", str(error))
            self.ops.remote_succeeded(operation, receipt)
        self.ops.record_local(operation, lambda oid, rec: self.record(key, oid, rec))
        return self.observe_callback(key, account)

    def reconcile_live_draft(self, entry, descriptor, account, handoff_generation=None):
        operation = entry["operation"]
        key = entry["id"]
        # A second request can only observe the first readback's durable verdict.
        with FileLock(self.root / "draft-read-locks" / (operation + ".lock")):
            op = self.ops.get(operation)
            if "receipt" in op:
                return self.reconcile(key, account)
            acknowledgement = op.get("publicationObservation")
            try:
                if op["state"] != "unknown" or op["payload"] != descriptor:
                    raise ValueError(WECHAT_DRAFT_EVIDENCE)
                scope = effect_recovery.receipt_scope(entry, descriptor)
                if self.directory.get(entry["account"])["platform"] != scope["platform"]:
                    raise ValueError(WECHAT_DRAFT_EVIDENCE)
                shared_descriptor = {**descriptor, "operationId": operation}
                receipt = self.draft_handoff.result(operation) if self.draft_handoff is not None else None
                if receipt is not None:
                    validate_receipt(entry, operation, receipt)
                    if acknowledgement is None:
                        acknowledgement = {
                            "requestId": receipt["requestId"],
                            "channelReceiptId": receipt["channelReceiptId"],
                            "observedAt": receipt["draftAcknowledgedAt"],
                        }
                        self.ops.mark_unknown(operation, WECHAT_DRAFT_EVIDENCE,
                                              publication_observation=acknowledgement)
                    validate_acknowledged_draft(descriptor, acknowledgement, receipt)
                    self.recover_shared_fee(entry, descriptor)
                else:
                    if self.draft_handoff is not None and self.recovery_read_only():
                        with self.db() as db:
                            return self.view(db, self.entry(db, key, account))
                    if self.draft_handoff is not None:
                        shared_acknowledgement = self.draft_handoff.acknowledgement(shared_descriptor)
                        if shared_acknowledgement is not None:
                            if acknowledgement is not None and acknowledgement != shared_acknowledgement:
                                raise ValueError(WECHAT_DRAFT_EVIDENCE)
                            if acknowledgement is None:
                                draft_id_for_readback(descriptor, shared_acknowledgement)
                                self.ops.mark_unknown(operation, WECHAT_DRAFT_EVIDENCE,
                                                      publication_observation=shared_acknowledgement)
                                acknowledgement = shared_acknowledgement
                    draft_id = draft_id_for_readback(descriptor, acknowledgement)
                    self.recover_shared_fee(entry, descriptor)
                    if self.draft_reader is None:
                        raise ValueError(WECHAT_DRAFT_EVIDENCE)
                    if self.draft_handoff is not None and handoff_generation is None:
                        handoff_generation = self.draft_handoff.claim_read(shared_descriptor)
                    readback = self.draft_reader(descriptor, draft_id)
                    receipt = {**scope, **verified_draft_evidence(descriptor, acknowledgement, readback)}
                    validate_receipt(entry, operation, receipt)
                    if self.draft_handoff is not None:
                        self.draft_handoff.settle(shared_descriptor, receipt, handoff_generation)
            except (HandoffPending, HTTPException, KeyError, OSError, RuntimeError, TypeError, ValueError):
                return self.mark(key, "unknown", WECHAT_DRAFT_EVIDENCE)
            self.ops.remote_succeeded(operation, receipt)
            self.ops.record_local(operation, lambda oid, rec: self.record(key, oid, rec))
            return self.observe_callback(key, account)

    def recover_invalid_receipt(self, entry, stored):
        if json.loads(entry["descriptor"])["mode"] != "simulation":
            return False
        operation = entry["operation"]

        @contextmanager
        def allow_replacement():
            with self.db() as db:
                current = self.entry(db, entry["id"])
                yield current["state"] in ("unknown", "dispatching", "record_pending") and (
                    db.execute(
                        "SELECT 1 FROM effect WHERE operation=? OR entry=?",
                        (operation, entry["id"]),
                    ).fetchone()
                    is None
                )

        def validate(candidate):
            validate_receipt(entry, operation, candidate)

        with allow_replacement() as allowed:
            if not allowed:
                return False
        try:
            replacement = self.channel.read(operation)
            if replacement is None:
                return False
            return self.ops.replace_invalid_receipt(
                operation, stored, replacement, validate, allow_replacement
            )
        except (ValueError, OSError):
            return False

    def observe_callback(self, key, account=None):
        with self.db() as db:
            e = self.entry(db, key, account)
            if effect_recovery.stored_effect(db, e)[1]:
                return self.view(db, e)
            # This reader is bound to the original operation. No present-day grant is escalated or reused.
            if json.loads(e["descriptor"])["mode"] == "simulation":
                event = self.channel.callback(e["operation"])
                effect_recovery.apply_event(db, e, event, stamp(self.clock()))
            return self.view(db, self.entry(db, key, account))

    def stop_external(self, key, account):
        platform = self.operation_platform(key, account)
        with running_writer(self.directory.root), self.authority.gate(platform, blocking=True):
            return self._stop_external(key, account)

    def _stop_external(self, key, account):
        from .recovery_fence import before_dispatch

        should_submit = False
        with self.db() as db:
            entry = self.entry(db, key, account)
            op = entry["operation"]
            descriptor = json.loads(entry["descriptor"])
            if descriptor.get("mode") != "simulation":
                raise HTTPException(409, "该渠道没有获准的远端取消接口")
            previous = db.execute(
                "SELECT request FROM cancellation_request WHERE operation=?", (op,)
            ).fetchone()
            if previous:
                cancel_id = previous[0]
            else:
                self.require_calendar_writer()
                if effect_recovery.stored_effect(db, entry)[1]:
                    raise HTTPException(409, effect_recovery.RECEIPT_MISMATCH)
                if entry["state"] not in (
                    "dispatching",
                    "unknown",
                    "record_pending",
                    "accepted",
                ):
                    raise HTTPException(409, "此操作没有待核查的远端作业")
                if not offline_enabled():
                    raise HTTPException(409, "该渠道没有获准的远端取消接口")
                self.authority.require_new(account)
                self.binding(
                    account,
                    descriptor["generation"],
                    descriptor["action"],
                    permission="cancel",
                )
                cancel_id = str(uuid5(NAMESPACE_URL, "stop:" + op))
                db.execute(
                    "INSERT INTO cancellation_request VALUES(?,?,NULL)", (op, cancel_id)
                )
                db.execute(
                    "INSERT OR IGNORE INTO effect_stop VALUES(?,?,?)",
                    (op, "取消请求待原渠道核查，原费用义务保留", stamp(self.clock())),
                )
                self.decision(db, key, "stop_requested", "已记录独立的原作业取消意图")
                try:
                    before_dispatch(
                        self.directory.root, "scheduled_cancel", cancel_id, {**descriptor, "operationId": op}
                    )
                except HTTPException as error:
                    if error.status_code != 409:
                        raise
                    # The independent intent survived a missing local record. Only read its receipt.
                else:
                    should_submit = True
        try:
            receipt = (
                self.channel.request_stop(op, cancel_id)
                if should_submit
                else self.channel.stop_receipt(cancel_id)
            )
        except ValueError:
            raise HTTPException(409, effect_recovery.CANCEL_RECEIPT_MISMATCH) from None
        with self.db() as db:
            self.record_cancel_receipt(db, key, op, cancel_id, receipt)
            return self.view(db, self.entry(db, key, account))

    def record_cancel_receipt(self, db, key, operation, request_id, receipt):
        if receipt is None:
            return
        if not effect_recovery.valid_cancel_receipt(operation, request_id, receipt):
            raise HTTPException(409, effect_recovery.CANCEL_RECEIPT_MISMATCH)
        previous = db.execute(
            "SELECT request,receipt FROM cancellation_request WHERE operation=?", (operation,)
        ).fetchone()
        if not previous or previous["request"] != request_id:
            raise HTTPException(409, effect_recovery.CANCEL_RECEIPT_MISMATCH)
        if previous["receipt"] is not None:
            try:
                original = json.loads(previous["receipt"])
            except (ValueError, TypeError):
                original = None
            if encode(original) != encode(receipt):
                raise HTTPException(409, "同一取消请求已有不同回执，远端停止仍未确认")
            return
        db.execute(
            "UPDATE cancellation_request SET receipt=? WHERE operation=?", (encode(receipt), operation)
        )
        reason = (
            "渠道已收到取消请求，作业是否停止仍未确认；保留原费用义务"
            if receipt["status"] == "request_received"
            else "渠道尚未找到原作业，取消未确认"
        )
        db.execute("UPDATE effect_stop SET reason=? WHERE operation=?", (reason, operation))
        self.decision(db, key, "stop_unconfirmed", reason)

    def _adopt_live_draft(self, db, entry, descriptor, receipt, billing):
        """Revalidate an acknowledged and read-back draft without invoking a platform adapter."""
        from .wechat_draft_preparations import WechatDraftPreparations

        limit = descriptor.get("maxFeeCents")
        observed = (billing["status"] == "observed" and isinstance(billing["bill"], str)
                    and billing["bill"].strip() and type(billing["actual"]) is int
                    and 0 <= billing["actual"] == entry["fee"])
        if (type(limit) is not int or not 0 <= entry["fee"] <= limit
                or not 0 <= billing["quote"] <= limit
                or not (observed or billing["status"] == "zero_quote")):
            raise HTTPException(409, "原草稿费用义务待核查，请核对原请求报价或账单")
        try:
            if entry["platform"] != "wechat-oa" or entry["state"] != "draft" or descriptor["action"] != "draft":
                raise ValueError
            original = self.ops.get(entry["operation"], recover_interrupted=False)
            if (original["state"] != "success" or original["platform"] != entry["platform"]
                    or original["idempotency_key"] != descriptor["requestId"]
                    or encode(original["payload"]) != encode(descriptor)
                    or encode(original["receipt"]) != encode(receipt)):
                raise ValueError
            validate_acknowledged_draft(descriptor, original["publicationObservation"], receipt)
            service = WechatDraftPreparations(self)
            key = descriptor["wechatDraftPreparationId"]
            prepared = service.owned(db, entry["account"], key)
            if any(prepared[k] != descriptor[k] for k in (
                "generation", "workId", "versionId", "reviewId", "wechatAppId", "draftContentSha256", "subject"
            )) or (prepared.get("channel") and not service.review_record(db, key, prepared)):
                raise ValueError
            # Read authority suffices for an existing delivery. A new creation grant is unrelated.
            _, package = service.current(entry["account"], prepared)
            return package
        except (HarnessError, KeyError, TypeError, ValueError, OSError):
            raise HTTPException(409, "原草稿的提交、读回或审批记录不一致，请核查原操作") from None

    def adopt(self, key, account):
        with running_writer(self.directory.root), self.db() as db:
            e = self.entry(db, key, account)
            self.require_calendar_writer()
            receipt, conflict = effect_recovery.stored_effect(db, e)
            if conflict:
                raise HTTPException(409, effect_recovery.RECEIPT_MISMATCH)
            d = json.loads(e["descriptor"])
            if e["state"] not in ("draft", "published", "manual_delivery"):
                raise HTTPException(409, "当前仅可采用已核对的草稿、发表或人工交付")
            billing = effect_recovery.status(db, e)["billing"]
            if d["mode"] == "live":
                package = self._adopt_live_draft(db, e, d, receipt, billing)
            else:
                if billing["status"] == "unconfirmed" or (
                    billing["quote"] > 0 and billing["status"] == "unreported"
                ):
                    raise HTTPException(409, "费用义务待核查")
                self.binding(account, d["generation"], d["action"], permission="identity")
                package = self.creatives.approved_package(
                    account, e["work"], d["versionId"], d["reviewId"]
                )
            match_manifest(d, package)
            inserted = db.execute(
                "INSERT OR IGNORE INTO adopted_effect VALUES(?,?,?,?)",
                (e["operation"], d["versionId"], d["reviewId"], stamp(self.clock())),
            )
            if inserted.rowcount:
                self.decision(db, key, "adopted", "核查结果已采用到当前作品")
            return self.view(db, e)

    def due_platforms(self):
        if self.recovery_read_only():
            return []
        with readonly(self.root / "calendar.sqlite3") as db:
            if not has_table(db, "entry"):
                return []
            return [
                row[0] for row in db.execute(
                    """SELECT platform FROM entry
                       WHERE state='dispatching' OR (state='scheduled' AND due<=?)
                       GROUP BY platform ORDER BY MIN(due),platform""",
                    (stamp(self.clock()),),
                )
            ]

    def due(self, platform=None, *, stopping=None):
        if self.recovery_read_only() or not (self.root / "calendar.sqlite3").exists():
            return
        platform_filter = "" if platform is None else " AND platform=?"
        platform_params = () if platform is None else (platform,)
        with self.db() as db:
            interrupted = db.execute(
                "SELECT id,platform FROM entry WHERE state='dispatching'"
                + platform_filter + " ORDER BY due LIMIT 50",
                platform_params,
            ).fetchall()
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM entry WHERE state='scheduled' AND due<=?"
                    + platform_filter + " ORDER BY due LIMIT 50",
                    (stamp(self.clock()), *platform_params),
                )
            ]
        for key, interrupted_platform in interrupted:
            if stopping is not None and stopping.is_set():
                return
            try:
                with ExitStack() as active:
                    try:
                        active.enter_context(self.authority.gate(interrupted_platform))
                    except HTTPException as error:
                        if error.status_code != 409:
                            raise
                        continue
                    if stopping is not None and stopping.is_set():
                        return
                    # Check again after acquiring the gate in case a runner finished.
                    with self.db() as db:
                        if self.entry(db, key)["state"] != "dispatching":
                            continue
                    self.reconcile(key)
            except Exception:
                logging.getLogger(__name__).exception("日历原操作中断，保留对账义务")
        for key in ids:
            if stopping is not None and stopping.is_set():
                return
            try:
                if stopping is None:
                    self.tick(key)
                else:
                    self.tick(key, stopping=stopping)
            except Exception:
                logging.getLogger(__name__).exception("日历原操作中断，保留对账义务")

    async def schedule(self):
        stopping = Event()
        tasks = {}
        waiting = deque()
        try:
            while True:
                for platform, task in list(tasks.items()):
                    if task.done():
                        del tasks[platform]
                        try:
                            task.result()
                        except Exception:
                            logging.getLogger(__name__).exception("无法检查作品排期")
                try:
                    platforms = await asyncio.to_thread(self.due_platforms)
                    waiting = deque(platform for platform in waiting if platform in platforms)
                    waiting.extend(platform for platform in platforms
                                   if platform not in tasks and platform not in waiting)
                    while waiting and len(tasks) < 4:
                        platform = waiting.popleft()
                        tasks[platform] = asyncio.create_task(
                            asyncio.to_thread(self.due, platform, stopping=stopping)
                        )
                except Exception:
                    logging.getLogger(__name__).exception("无法检查作品排期")
                await asyncio.sleep(2)
        finally:
            # Running threads own the original fences until their current operation exits.
            stopping.set()
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)


def routes(store):
    router = APIRouter(prefix="/api/creative-calendar")
    from .wechat_draft_preparations import PrepareDraft, ReviewChannelDraft, WechatDraftPreparations

    preparations = WechatDraftPreparations(store)

    def owner(req):
        a = selected_account(store.directory, req)
        if not a:
            raise HTTPException(403, "请先选择经营账号")
        return a

    from . import channel_rehearsal
    rehearsal = channel_rehearsal.enabled(store.directory)
    if rehearsal:
        channel_rehearsal.register(router, store, owner)

    def owned_work_ids(account):
        with store.creatives.runs.db() as db:
            return {
                row["id"] for row in db.execute("SELECT id FROM allocation_work WHERE account=?", (account,))
            }

    @router.post("/recovery-evidence-batch")
    def account_recovery_evidence_batch(request: Request, body: AccountRecoveryEvidenceBatch):
        account = owner(request)
        from .recovery import prepare_account_recovery_evidence_batch

        return prepare_account_recovery_evidence_batch(
            store.directory.root, account, owned_work_ids(account), body.watermark,
            [entry.model_dump(exclude_none=True) for entry in body.entries],
            include_coverage=body.includeCoverage,
        )

    @router.get("")
    def listing(request: Request, response: Response):
        a = owner(request)
        account = store.directory.get(a)
        fixture = offline_enabled()
        read_only_reason = store.recovery_read_only()
        with store.db() as db:
            items = [
                store.view(db, r)
                for r in db.execute(
                    "SELECT * FROM entry WHERE account=? ORDER BY rowid DESC", (a,)
                )
            ]
            availability = store.channel_availability(db, account, fixture=fixture)
        briefs = store.work_briefs(a)
        approved = store.catalog(a)
        current = {(row["versionId"], row["reviewId"]) for row in approved}
        binding = (store.directory.binding_status(a, account["bindingGeneration"])
                   if account.get("bound") else {"state": "unbound", "actions": []})
        for item in items:
            latest = briefs.get(item.get("workId"))
            item["currentBrief"] = latest
            if item["state"] not in ("scheduled", "paused", "awaiting_handoff"):
                continue
            checks = []
            if store.brief_changed(item, latest):
                checks.append("活动简报已变化，请核对新目标与时段")
            if (item.get("versionId"), item.get("reviewId")) not in current:
                checks.append("作品或整体审批已变化，请核对当前已审版本")
            if item.get("generation") != account["bindingGeneration"]:
                checks.append("目标账号已改绑，请核对原操作")
            elif account.get("bound") and "identity" not in binding["actions"]:
                checks.append("原账号身份授权已失效，请核对绑定")
            elif item.get("mode") == "live" and "draft_create" not in binding["actions"]:
                checks.append("原平台草稿授权不可用，请核对账号授权")
            elif item.get("mode") == "simulation" and not availability["available"]:
                checks.append(availability["reason"])
            item["preflight"] = checks
        profile = store.delivery_preferences(a)
        if owner(request) != a or store.directory.get(a)["bindingGeneration"] != account["bindingGeneration"]:
            raise HTTPException(409, "经营账号或绑定已变化，请重新读取排期")
        response.headers["Cache-Control"] = "no-store"
        return {
            "account": account,
            "preferences": profile,
            "authorization": {"state": binding["state"], "actions": binding["actions"]},
            "approved": approved,
            "items": items,
            "fixture": fixture,
            **({"rehearsal": True} if rehearsal and channel_rehearsal.enabled(store.directory) else {}),
            "channelAvailability": availability,
            "now": stamp(store.clock()),
            "recoveryReadOnly": read_only_reason is not None,
            **({"recoveryReadOnlyReason": read_only_reason} if read_only_reason else {}),
        }

    @router.post("")
    def create(request: Request, body: Plan):
        return store.create(owner(request), body)

    @router.get("/wechat-draft-preparations")
    def list_wechat_draft_preparations(request: Request, workId: UUID):
        return preparations.listing(owner(request), workId)

    @router.post("/wechat-draft-preparations")
    def prepare_wechat_draft(request: Request, body: PrepareDraft):
        a = owner(request)
        with running_writer(store.directory.root):
            store.require_calendar_writer()
            return preparations.prepare(a, body)

    @router.get("/wechat-channel-assets")
    def wechat_channel_assets(workId: UUID, versionId: UUID, reviewId: UUID, request: Request):
        return preparations.assets(owner(request), workId, versionId, reviewId)

    @router.get("/wechat-draft-preparations/{preparation_id}/channel")
    def wechat_channel_details(preparation_id: UUID, request: Request):
        return preparations.channel_details(owner(request), preparation_id)

    @router.post("/wechat-draft-preparations/{preparation_id}/check-media")
    def check_wechat_channel_media(preparation_id: UUID, request: Request):
        return preparations.check_media(owner(request), preparation_id)

    @router.post("/wechat-draft-preparations/{preparation_id}/channel-review")
    def review_wechat_channel(preparation_id: UUID, request: Request, body: ReviewChannelDraft):
        a = owner(request)
        with running_writer(store.directory.root):
            store.require_calendar_writer()
            return preparations.review_channel(a, preparation_id, body)

    @router.post("/wechat-draft-preparations/{preparation_id}/schedule")
    def queue_wechat_draft(preparation_id: UUID, request: Request, body: QueueWeChatDraft):
        return store.queue_wechat_draft(owner(request), preparation_id, body)

    @router.get("/wechat-draft-preparations/{preparation_id}/schedule-readiness")
    def wechat_draft_schedule_readiness(preparation_id: UUID, request: Request):
        return preparations.schedule_readiness(owner(request), preparation_id)

    @router.get("/{key}/manual-archive")
    @router.head("/{key}/manual-archive", include_in_schema=False)
    def manual_archive(key: str, request: Request):
        return store.manual_archive(key, owner(request))

    @router.post("/{key}/handoff")
    def confirm_manual(key: str, body: Handoff, request: Request):
        return store.handoff(key, owner(request), body)

    @router.get("/works/{work}/effects")
    def work_effects(work: UUID, request: Request, response: Response):
        a = owner(request)
        with store.creatives.runs.db() as db:
            store.creatives.runs.owner(db, a, str(work))
            jobs = []
            for row in db.execute(
                """SELECT r.id runId,a.id attemptId,a.node,n.kind,a.generation,q.id requestId,
                    q.state,q.fee_status feeStatus,q.fee_cents feeCents,q.process_ended ended,q.detail
                    FROM work_run_request q JOIN work_run_attempt a ON q.attempt=a.id JOIN work_run r ON r.id=a.run
                    JOIN work_run_node n ON n.run=r.id AND n.key=a.node WHERE r.work=? AND r.account=? ORDER BY q.rowid DESC""",
                (str(work), a),
            ):
                result = dict(row)
                result["reason"] = json.loads(result.pop("detail")).get("reason", "")
                jobs.append(result)
        with store.db() as db:
            entries = [
                store.view(db, r)
                for r in db.execute(
                    "SELECT * FROM entry WHERE account=? AND work=? ORDER BY rowid DESC",
                    (a, str(work)),
                )
            ]
        from .recovery import account_recovery_batch_work_count, work_recovery

        recovery = work_recovery(store.directory.root, a, str(work))
        if recovery and recovery["phase"] == "target_frozen":
            work_count = account_recovery_batch_work_count(
                store.directory.root, a, owned_work_ids(a), recovery["watermark"],
            )
            if work_count > 1:
                recovery["accountBatchWorks"] = work_count
        response.headers["Cache-Control"] = "no-store"
        return {
            "accountId": a, "workId": str(work), "effects": entries, "jobs": jobs,
            "recovery": recovery,
        }

    @router.post("/works/{work}/recovery-evidence")
    def recovery_evidence(work: UUID, request: Request, body: RecoveryEvidence):
        account = owner(request)
        with store.creatives.runs.db() as db:
            store.creatives.runs.owner(db, account, str(work))
        from .recovery import prepare_work_recovery_evidence

        return prepare_work_recovery_evidence(
            store.directory.root, account, str(work), body.watermark,
            body.model_dump(exclude={"watermark"}, exclude_none=True),
        )

    @router.post("/works/{work}/recovery-evidence-batch")
    def recovery_evidence_batch(work: UUID, request: Request, body: RecoveryEvidenceBatch):
        account = owner(request)
        with store.creatives.runs.db() as db:
            store.creatives.runs.owner(db, account, str(work))
        from .recovery import prepare_work_recovery_evidence_batch

        return prepare_work_recovery_evidence_batch(
            store.directory.root, account, str(work), body.watermark,
            [entry.model_dump(exclude_none=True) for entry in body.entries],
        )

    @router.post("/{key}/callback")
    def callback(key: str, request: Request):
        return store.reconcile(key, owner(request))

    @router.post("/{key}/stop")
    def stop_remote(key: str, request: Request):
        return store.stop_external(key, owner(request))

    @router.post("/{key}/adopt")
    def adopt_effect(key: str, request: Request):
        return store.adopt(key, owner(request))

    @router.post("/{key}/reschedule")
    def reschedule(key: str, body: ScheduleChange, request: Request):
        return store.reschedule(key, owner(request), body)

    @router.post("/{key}/withdraw")
    def withdraw(key: str, request: Request):
        return store.withdraw(key, owner(request))

    @router.post("/{key}/trigger")
    def trigger(key: str, request: Request):
        return store.tick(key, owner(request))

    @router.post("/{key}/reconcile")
    def reconcile(key: str, request: Request):
        return store.reconcile(key, owner(request))

    return router
