"""Account-owned publication cutover. Original effect lookup stays open in every phase."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import sqlite3
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .effect_recovery import checked_cancel_receipt, stored_effect, target_write_barrier
from .file_lock import FileLock
from .operating_accounts_api import selected_account
from .recovery_fence import require_dispatch


PHASES = {
    "shadow": {"unmanaged"},
    "draining": {"shadow"},
    "new": {"draining"},
    "manual": {"draining", "new"},
}
PENDING = ("scheduled", "paused", "dispatching", "unknown", "record_pending")
LEGACY_UNRESOLVED = ("prepared", "submitting", "unknown", "remote_succeeded")


def digest(value):
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def pending_cancellation(item):
    cancel = item.get("cancellation")
    return cancel is not None and cancel["acknowledgement"] is None


@contextmanager
def readonly(path):
    if not path.is_file():
        yield None
        return
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    ) as db:
        db.row_factory = sqlite3.Row
        yield db


def has_table(db, name):
    return (
        db
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


class Transition(BaseModel):
    accountId: UUID
    phase: Literal["shadow", "draining", "new", "manual"]
    epoch: int = Field(ge=0)
    generation: int = Field(ge=0)
    inventoryDigest: str = Field(default="", max_length=64)
    reason: str = Field(min_length=1, max_length=300)


class DispatchAuthority:
    def __init__(self, directory, legacy_root=None, *, shared_wechat_draft=False):
        self.directory = directory
        self.root = directory.root
        self.path = self.root / "dispatch-authority.sqlite3"
        self.legacy_root = legacy_root
        self.shared_wechat_draft = shared_wechat_draft

    @contextmanager
    def gate(self, platform, *, blocking=False):
        # Platform-only callers and account-scoped callers share this handoff fence.
        key = sha256(platform.encode()).hexdigest()
        lock = FileLock(self.root / "dispatch-authority-locks" / (key + ".lock"))
        if not lock.acquire(blocking=blocking):
            raise HTTPException(409, "渠道写权正在重查，请稍后刷新")
        try:
            yield
        finally:
            lock.close()

    def current(self, account):
        with readonly(self.path) as db:
            row = (
                db.execute(
                    "SELECT a.phase,a.epoch,e.generation AS authorityGeneration FROM authority a JOIN authority_event e USING(account,epoch) WHERE a.account=?",
                    (account,),
                ).fetchone()
                if has_table(db, "authority")
                else None
            )
            return (
                dict(row)
                if row
                else {"phase": "unmanaged", "epoch": 0, "authorityGeneration": None}
            )

    def require_legacy(self, platform):
        require_dispatch(self.root)
        if platform == "wechat-oa" and self.shared_wechat_draft:
            raise HTTPException(409, "公众号已启用共享草稿账本，请从原日历提交或核查原操作。")
        with readonly(self.path) as db:
            if (
                has_table(db, "authority")
                and db.execute(
                    """SELECT 1 FROM authority WHERE platform=? AND phase IN ('draining','new','manual') LIMIT 1""",
                    (platform,),
                ).fetchone()
            ):
                raise HTTPException(
                    409,
                    "该平台已有账号停止旧领取；旧入口不能辨认目标，请使用明确账号或人工交付",
                )
        with readonly(self.root / "publication-calendar/calendar.sqlite3") as db:
            if db is not None and target_write_barrier(db, platform):
                raise HTTPException(
                    409, "该平台有待核查操作；旧入口不能辨认目标，请先核查原操作"
                )

    def require_new(self, account, epoch=None):
        require_dispatch(self.root)
        state = self.current(account)
        if epoch is not None and epoch != state["epoch"]:
            raise HTTPException(409, "排期写权代次已失效；原操作仍可核查")
        if state["phase"] not in ("unmanaged", "new"):
            raise HTTPException(409, "当前账号未开放新写入；可用人工交付或核查原操作")
        if (
            state["phase"] == "new"
            and self.directory.get(account)["bindingGeneration"]
            != state["authorityGeneration"]
        ):
            raise HTTPException(409, "绑定已改绑，写权须重新核对")
        return state["epoch"]

    def legacy_projection(self, account):
        path = self.root / "accounts.sqlite3"
        with readonly(path) as db:
            rows = (
                [
                    dict(row)
                    for row in db.execute(
                        """SELECT r.id,r.batch,r.path,r.kind,r.original,r.owner,r.phase,r.state,f.sha,f.size
                       FROM legacy_ref r JOIN legacy_file f USING(batch,path)
                       WHERE r.owner IS NULL OR r.owner=? ORDER BY r.id""",
                        (account,),
                    )
                ]
                if has_table(db, "legacy_ref")
                else []
            )
        return {
            "records": len(rows),
            "files": len({(row["batch"], row["path"]) for row in rows}),
            "owned": sum(row["owner"] == account for row in rows),
            "unassigned": sum(row["owner"] is None for row in rows),
            "digest": digest(rows),
        }

    def legacy_operations(self, account, platform):
        old = []
        if self.legacy_root is not None:
            for path in sorted(
                (self.legacy_root() / "operations").glob("*/operation.json")
            ):
                try:
                    data = json.loads(path.read_text())
                except FileNotFoundError:
                    continue
                except (OSError, ValueError) as exc:
                    raise HTTPException(503, "旧操作账无法安全盘点") from exc
                owner = data["payload"].get("accountId")
                if data["platform"] == platform and owner in (None, account):
                    state = data["state"]
                    if (path.parent / "receipt.json").is_file():
                        state = (
                            "success"
                            if data["local_record_state"] == "complete"
                            else "remote_succeeded"
                        )
                    old.append(
                        {
                            "operationId": data["operation_id"],
                            "payloadSha256": data["payload_hash"],
                            "owner": owner,
                            "state": state,
                        }
                    )
        return old

    def require_settled_legacy(self, account, platform):
        if any(
            item["state"] in ("submitting", "unknown", "remote_succeeded")
            for item in self.legacy_operations(account, platform)
        ):
            raise HTTPException(409, "同一目标有旧发布待核查；请先核对原操作")

    def inventory(self, account, platform):
        calendar = self.root / "publication-calendar/calendar.sqlite3"
        scoped = []
        with readonly(calendar) as db:
            if has_table(db, "entry"):
                effects = has_table(db, "effect")
                billing = has_table(db, "charge_obligation")
                columns = (
                    "b.status billing,b.quote quote,b.actual actual"
                    if billing
                    else "NULL billing,NULL quote,NULL actual"
                )
                join = (
                    "LEFT JOIN charge_obligation b ON b.operation=e.operation"
                    if billing
                    else ""
                )
                if has_table(db, "cancellation_request"):
                    columns += ",c.request cancel_request,c.receipt cancel_receipt"
                    join += (
                        " LEFT JOIN cancellation_request c ON c.operation=e.operation"
                    )
                else:
                    columns += ",NULL cancel_request,NULL cancel_receipt"
                for row in db.execute(
                    f"""SELECT e.*,{columns} FROM entry e {join}
                       WHERE e.account=? ORDER BY e.rowid""",
                    (account,),
                ):
                    d = json.loads(row["descriptor"])
                    conflict = effects and stored_effect(db, row)[1]
                    billing_state = "unconfirmed" if conflict else row["billing"]
                    state = (
                        "record_pending"
                        if conflict and row["state"] != "dispatching"
                        else row["state"]
                    )
                    if not billing_state and state in (
                        "accepted",
                        "draft",
                        "published",
                        "unknown",
                        "record_pending",
                        "dispatching",
                    ):
                        billing_state = "unreported"
                    item = {
                        "operationId": row["operation"],
                        "state": state,
                        "requestId": d["requestId"],
                        "versionId": d["versionId"],
                        "bindingGeneration": d["generation"],
                        "epoch": d.get("authorityEpoch", 0),
                        "action": d["action"],
                        "billing": billing_state,
                        "quote": row["quote"],
                        "actual": None if conflict else row["actual"],
                    }
                    if row["cancel_request"] is not None:
                        receipt = checked_cancel_receipt(
                            row["operation"],
                            row["cancel_request"],
                            row["cancel_receipt"],
                        )
                        item["cancellation"] = {
                            "requestId": row["cancel_request"],
                            "acknowledgement": receipt["status"] if receipt else None,
                        }
                    scoped.append(item)
        old = self.legacy_operations(account, platform)
        with readonly(self.root / "accounts.sqlite3") as db:
            archived = (
                [
                    dict(row)
                    for row in db.execute(
                        """SELECT original operationId,phase,state,r.owner,f.sha payloadSha256
                       FROM legacy_ref r JOIN legacy_file f USING(batch,path)
                       WHERE r.owner=? AND r.kind='平台操作' ORDER BY r.id""",
                        (account,),
                    )
                ]
                if has_table(db, "legacy_ref")
                else []
            )
        return {"legacy": old, "legacyArchive": archived, "current": scoped}

    def view(self, account):
        binding = self.directory.get(account)
        platform = binding["platform"]
        inventory = self.inventory(account, platform)
        projection = self.legacy_projection(account)
        with readonly(self.path) as db:
            history = (
                [
                    dict(row)
                    for row in db.execute(
                        "SELECT epoch,phase,generation,reason,projection,inventory FROM authority_event WHERE account=? ORDER BY epoch",
                        (account,),
                    )
                ]
                if has_table(db, "authority_event")
                else []
            )
        return {
            "accountId": account,
            "platform": platform,
            "bindingGeneration": binding["bindingGeneration"],
            **self.current(account),
            "legacyProjection": projection,
            "inventory": inventory,
            "inventoryDigest": digest(inventory),
            "history": history,
            "pending": sum(
                item["state"] in PENDING or pending_cancellation(item)
                for item in inventory["current"]
            ),
            "unknownFees": sum(
                item["billing"] in ("unconfirmed", "unreported")
                for item in inventory["current"]
            ),
            "unresolvedLegacy": sum(
                item["state"] in LEGACY_UNRESOLVED for item in inventory["legacy"]
            ),
        }

    def transition(self, account, command):
        if not command.reason.strip():
            raise HTTPException(422, "请填写切流依据")
        platform = self.directory.get(account)["platform"]
        with self.gate(platform):
            before = self.view(account)
            if (before["epoch"], before["bindingGeneration"]) != (
                command.epoch,
                command.generation,
            ):
                raise HTTPException(409, "账号或写权代次已变更，请重新盘点")
            if before["phase"] not in PHASES[command.phase]:
                raise HTTPException(409, "当前写权阶段不接受此动作")
            if command.phase == "new":
                if before["authorityGeneration"] != command.generation:
                    raise HTTPException(409, "旧领取停点与当前绑定代次不同，请回切人工")
                if before["inventoryDigest"] != command.inventoryDigest:
                    raise HTTPException(409, "原操作盘点有变更，请刷新后确认")
                if any(
                    item["state"] in ("submitting", "unknown")
                    for item in before["inventory"]["legacy"]
                ):
                    raise HTTPException(
                        409, "旧操作仍有写入中或未知结果；先核账或回切人工"
                    )
                if any(
                    item["state"] == "dispatching"
                    for item in before["inventory"]["current"]
                ):
                    raise HTTPException(409, "仍有操作在发出；先核查原操作")
                if any(
                    pending_cancellation(item)
                    for item in before["inventory"]["current"]
                ):
                    raise HTTPException(
                        409, "仍有取消请求待核查；先核查原操作或回切人工"
                    )
            self.root.mkdir(parents=True, exist_ok=True)
            epoch = command.epoch + 1
            with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS authority(account TEXT PRIMARY KEY,platform TEXT,phase TEXT,epoch INTEGER);
                    CREATE TABLE IF NOT EXISTS authority_event(account TEXT,epoch INTEGER,phase TEXT,generation INTEGER,
                        reason TEXT,projection TEXT,inventory TEXT,PRIMARY KEY(account,epoch));
                """)
                db.execute(
                    """INSERT INTO authority VALUES(?,?,?,?) ON CONFLICT(account) DO UPDATE
                       SET phase=excluded.phase,epoch=excluded.epoch""",
                    (account, platform, command.phase, epoch),
                )
                db.execute(
                    "INSERT INTO authority_event VALUES(?,?,?,?,?,?,?)",
                    (
                        account,
                        epoch,
                        command.phase,
                        command.generation,
                        command.reason,
                        before["legacyProjection"]["digest"],
                        before["inventoryDigest"],
                    ),
                )
            return self.view(account)


def routes(authority):
    router = APIRouter(prefix="/api/dispatch-authority")

    def owner(request):
        account = selected_account(authority.directory, request)
        if not account:
            raise HTTPException(403, "请先选择经营账号")
        return account

    @router.get("")
    def listing(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return authority.view(owner(request))

    @router.post("")
    def transition(command: Transition, request: Request):
        account = owner(request)
        if account != str(command.accountId):
            raise HTTPException(403, "当前经营账号与写权变更目标不同")
        return authority.transition(account, command)

    return router
