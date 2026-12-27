"""Account-scoped delivery of a frozen creative. Human declarations are append-only."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask
from starlette.datastructures import Headers

from .creative_versions import CreativeStore
from .creative_approval import match_manifest
from .dispatch_authority import has_table, readonly
from .manual_publish import handoff_instructions, validate_work_link
from .operating_accounts_api import selected_account
from .recovery import calendar_read_only_reason
from .recovery_fence import running_writer


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commandId: UUID
    accountId: UUID
    versionId: UUID
    reviewId: UUID


class ManualDeclaration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commandId: UUID
    accountId: UUID
    platform: str = Field(min_length=1, max_length=50)
    action: Literal["handoff", "confirm"]
    actor: str = Field(min_length=1, max_length=100)
    on: date
    recipient: str = Field(default="", max_length=100)
    link: str = Field(default="", max_length=4096)
    platformChanges: str = Field(default="", max_length=4000, exclude_if=lambda value: not value)
    simulation: bool = Field(default=False, strict=True)


def specific_work_link(platform: str, value: str) -> str:
    try:
        link = validate_work_link(platform, value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    url = urlsplit(link)
    path = url.path.rstrip("/")
    host = url.hostname or ""
    query = parse_qs(url.query)
    ordinary = {
        "xiaohongshu": r"/(?:explore|discovery/item)/[A-Fa-f0-9]{24}",
        "douyin": r"/(?:video|note|share/video)/[0-9]+",
        "kuaishou": r"/(?:short-video|photo|f)/[A-Za-z0-9_-]+",
        "zhihu": r"/(?:p/[0-9]+|question/[0-9]+/answer/[0-9]+|zvideo/[0-9]+)",
        "juejin": r"/(?:post|pin)/[0-9]+",
        "twitter-x": r"/(?:[A-Za-z0-9_]+|i/web)/status/[0-9]+",
        "toutiao": r"/(?:article|video|w)/[0-9]+",
        "bilibili": r"/(?:video/(?:BV[A-Za-z0-9]+|av[0-9]+)|read/cv[0-9]+)",
        "wechat-oa": r"/s/[A-Za-z0-9_-]+",
    }
    short_hosts = {
        "xhslink.com",
        "www.xhslink.com",
        "v.douyin.com",
        "v.kuaishou.com",
        "b23.tv",
        "www.b23.tv",
    }
    valid = bool(re.fullmatch(ordinary.get(platform, r"(?!)"), path))
    if host in short_hosts:
        valid |= bool(re.fullmatch(r"/(?:a/)?[A-Za-z0-9_-]{4,}", path))
    if platform == "wechat-oa" and path == "/s":
        valid = (
            all(query.get(key) for key in ("__biz", "mid", "idx", "sn"))
            and query["mid"][0].isdigit()
        )
    if platform == "weixin-channels":
        valid = path == "/web/pages/feed" and bool(
            query.get("id") or query.get("exportid")
        )
    if not valid:
        raise HTTPException(
            422, "请填写该平台具体作品的链接，主页或后台入口不能定位作品"
        )
    return link


def archive_hash(path):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class DeliveryArchiveResponse(FileResponse):
    async def __call__(self, scope, receive, send):
        if scope["method"] != "GET" or "range" in Headers(scope=scope):
            self.background = None
            return await super().__call__(scope, receive, send)

        # Stream the body ourselves so the receipt depends on the final body send.
        extensions = dict(scope.get("extensions", {}))
        extensions.pop("http.response.pathsend", None)
        completed = False
        background = self.background
        self.background = None

        async def track_completion(message):
            nonlocal completed
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = True

        await super().__call__({**scope, "extensions": extensions}, receive, track_completion)
        if completed and background is not None:
            await background()


@contextmanager
def manual_target(directory, account):
    """Keep role and identity fixed through a delivery commit. Unbound manual work stays local."""
    with directory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        directory.require_publish_allowed(db, account)
        row = directory._row(db, account)
        if row["grant_id"]:
            directory._resolve(row, row["generation"], "identity")
        yield directory._view(row)


def _require_original_target(target, row):
    manifest = json.loads(row["manifest"])
    if ((row["account"], row["platform"], row["generation"]) != (
            target["accountId"], target["platform"], target["bindingGeneration"])
            or (manifest["accountId"], manifest["platform"], manifest["bindingGeneration"],
                manifest["boundAtExport"], manifest.get("subjectAtExport")) != (
                target["accountId"], target["platform"], target["bindingGeneration"],
                target["bound"], target["subject"])):
        raise HTTPException(409, "交付目标已变化，请按当前账号重新导出")


class Deliveries:
    def __init__(self, directory):
        self.creatives = CreativeStore(directory)
        self.directory = directory
        self.archives = directory.root / "manual-delivery-files"

    @staticmethod
    def tables(db):
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery(
          id TEXT PRIMARY KEY, account TEXT NOT NULL, work TEXT NOT NULL, version TEXT NOT NULL REFERENCES creative_version,
          review TEXT NOT NULL REFERENCES creative_review, platform TEXT NOT NULL, generation INTEGER NOT NULL,
          manifest TEXT NOT NULL, digest TEXT NOT NULL, UNIQUE(account,work,version,review,platform,generation))""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery_event(
          seq INTEGER PRIMARY KEY, delivery TEXT NOT NULL REFERENCES manual_delivery, action TEXT NOT NULL,
          actor TEXT NOT NULL, recipient TEXT NOT NULL, declared_on TEXT NOT NULL, recorded_at TEXT NOT NULL, link TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery_changes(
          event INTEGER PRIMARY KEY REFERENCES manual_delivery_event(seq), description TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery_command(
          id TEXT PRIMARY KEY, payload TEXT NOT NULL, delivery TEXT NOT NULL REFERENCES manual_delivery)""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery_simulation(
          delivery TEXT PRIMARY KEY REFERENCES manual_delivery)""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_delivery_archive_receipt(
          delivery TEXT NOT NULL REFERENCES manual_delivery, digest TEXT NOT NULL, served_at TEXT NOT NULL,
          PRIMARY KEY(delivery,digest))""")

    @staticmethod
    def row(db, did, account):
        found = db.execute(
            "SELECT * FROM manual_delivery WHERE id=? AND account=?", (did, account)
        ).fetchone()
        if not found:
            raise HTTPException(404, "当前账号没有此人工交付")
        return found

    @staticmethod
    def archive_served_at_in(db, account, delivery, digest):
        archive_receipt = db.execute(
            """SELECT r.served_at FROM manual_delivery_archive_receipt r
               JOIN manual_delivery d ON d.id=r.delivery AND d.digest=r.digest
               WHERE d.account=? AND r.delivery=? AND r.digest=?""",
            (account, delivery, digest),
        ).fetchone()
        return archive_receipt["served_at"] if archive_receipt else None

    def archive_served_at(self, account, delivery, digest):
        with readonly(self.directory.root / "signals.sqlite3") as db:
            if has_table(db, "manual_delivery_archive_receipt"):
                return self.archive_served_at_in(db, account, delivery, digest)
        return None

    def view(self, db, row):
        events = [
            dict(e)
            for e in db.execute(
                "SELECT seq,action,actor,recipient,declared_on AS declaredOn,recorded_at AS recordedAt,link FROM manual_delivery_event WHERE delivery=? ORDER BY seq",
                (row["id"],),
            )
        ]
        if has_table(db, "manual_delivery_changes"):
            changes = dict(db.execute(
                """SELECT e.seq,c.description FROM manual_delivery_event e
                   JOIN manual_delivery_changes c ON c.event=e.seq WHERE e.delivery=?""", (row["id"],)
            ))
            for event in events:
                if event["seq"] in changes:
                    event["platformChanges"] = changes[event["seq"]]
        for event in events:
            event.pop("seq")
        confirmed = next(
            (e for e in reversed(events) if e["action"] == "confirm"), None
        )
        manifest = json.loads(row["manifest"])
        verification = None
        simulation = has_table(db, "manual_delivery_simulation") and bool(db.execute(
            "SELECT 1 FROM manual_delivery_simulation WHERE delivery=?", (row["id"],)
        ).fetchone())
        if confirmed and not simulation and confirmed["link"] and manifest["boundAtExport"]:
            from .scheduled_effects import verified_delivery_receipt

            verification = verified_delivery_receipt(
                self.directory.root, manifest, confirmed["link"]
            )
        first_confirmation = next((e for e in events if e["action"] == "confirm"), None)
        return {
            **manifest,
            "archiveSha256": row["digest"],
            "archiveServedAt": self.archive_served_at_in(db, row["account"], row["id"], row["digest"]),
            "downloadUrl": f"/api/manual-deliveries/{row['id']}/archive",
            "handoffState": "handed_off"
            if any(e["action"] == "handoff" for e in events)
            else "prepared",
            "manualConfirmed": confirmed is not None,
            "simulation": simulation,
            "workLink": confirmed["link"] if confirmed else "",
            "linkPending": confirmed is not None and not confirmed["link"],
            "events": events,
            "manualPublishedOn": first_confirmation["declaredOn"]
            if first_confirmation
            else None,
            "platformVerification": verification,
        }

    def replay(self, db, command, payload, account):
        row = db.execute(
            "SELECT payload,delivery FROM manual_delivery_command WHERE id=?",
            (str(command),),
        ).fetchone()
        if not row:
            return None
        if row["payload"] != payload:
            raise HTTPException(409, "命令编号已用于其他交付或内容")
        return self.view(db, self.row(db, row["delivery"], account))

    def committed_handoff(self, account, did, req):
        """Read the original declaration after a scheduled handoff interrupted its calendar commit."""
        with readonly(self.directory.root / "signals.sqlite3") as db:
            command = db.execute(
                """SELECT c.payload, c.delivery, d.account, d.platform
                   FROM manual_delivery_command c JOIN manual_delivery d ON d.id=c.delivery
                   WHERE c.id=?""",
                (str(req.commandId),),
            ).fetchone()
            if command is None:
                return None
            conflict = "原交接命令与当前交付、记录人或接收人不符"
            if (command["delivery"], command["account"], command["platform"]) != (
                did, account, req.platform,
            ):
                raise HTTPException(409, conflict)
            try:
                command_account, command_delivery, payload = json.loads(command["payload"])
                original = ManualDeclaration(commandId=req.commandId, **payload)
            except (TypeError, ValueError):
                raise HTTPException(409, conflict) from None
            if (
                (command_account, command_delivery, str(original.accountId), original.platform)
                != (account, did, account, req.platform)
                or original.action != "handoff"
                or original.link.strip()
                or (original.actor.strip(), original.recipient.strip())
                != (req.actor.strip(), req.recipient.strip())
            ):
                raise HTTPException(409, conflict)
            event = db.execute(
                """SELECT 1 FROM manual_delivery_event
                   WHERE delivery=? AND action='handoff' AND actor=? AND recipient=?
                     AND declared_on=? AND link=''""",
                (did, original.actor.strip(), original.recipient.strip(), original.on.isoformat()),
            ).fetchone()
            if event is None:
                raise HTTPException(409, "原交接命令没有可核对的交接记录")
            return original

    def make_archive(self, manifest, files, *, expected_digest=None):
        self.archives.mkdir(exist_ok=True, parents=True)
        fd, name = tempfile.mkstemp(dir=self.archives, suffix=".part")
        os.close(fd)
        staged = Path(name)
        try:
            with ZipFile(staged, "w") as z:
                # Stable member metadata permits a byte-identical rebuild from immutable creative blobs.
                zip_time = datetime.fromisoformat(manifest["createdAt"]).timetuple()[:6]

                def add(name, content, compression):
                    info = ZipInfo(name, date_time=zip_time)
                    info.create_system = 3
                    info.external_attr = 0o600 << 16
                    z.writestr(info, content, compress_type=compression)

                for f in files:
                    if (
                        f["name"] != Path(f["name"]).name
                        or sha256(f["content"]).hexdigest() != f["sha256"]
                    ):
                        raise HTTPException(409, "审阅原件的文件名或摘要不一致")
                    add("作品/" + f["name"], f["content"], ZIP_STORED)
                instructions = handoff_instructions(manifest["platform"], "作品")
                instructions += f"\n目标账号：{manifest['accountName']}（{manifest['accountId']}）\n作品 v{manifest['versionNumber']} · {manifest['versionId']}\n已审批动作政策：{manifest['policy']}\n"
                add("使用说明.txt", instructions, ZIP_DEFLATED)
                add("title.txt", manifest["title"], ZIP_DEFLATED)
                add(
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2),
                    ZIP_DEFLATED,
                )
            digest = archive_hash(staged)
            if expected_digest is not None and digest != expected_digest:
                raise HTTPException(
                    409, "原交付 ZIP 无法按冻结摘要恢复，请核对备份"
                )
            os.replace(staged, self.archives / (digest + ".zip"))
            return digest
        finally:
            staged.unlink(missing_ok=True)

    def create(self, account, work, req, *, scheduled_target=None):
        payload = encoded(
            [account, work, req.model_dump(mode="json", exclude={"commandId"})]
        )
        with running_writer(self.directory.root), ExitStack() as guard, self.creatives.db() as db:
            self.tables(db)
            previous = self.replay(db, req.commandId, payload, account)
            if previous:
                return previous
            with manual_target(self.directory, account) as initial:
                generation = initial["bindingGeneration"]
            approved = self.creatives.approved_package_in(
                db, account, work, req.versionId, req.reviewId
            )
            target = guard.enter_context(manual_target(self.directory, account))
            if target["bindingGeneration"] != generation:
                raise HTTPException(409, "导出期间目标账号已改绑，请重新核对")
            if scheduled_target is not None and (
                target["bindingGeneration"], target["platform"], target["subject"]
            ) != (scheduled_target["generation"], scheduled_target["platform"], scheduled_target["subject"]):
                raise HTTPException(409, "人工排期的目标账号已变化，请重新安排")
            if scheduled_target is not None and scheduled_target.get("files") is not None:
                match_manifest(scheduled_target, approved)
            existing = db.execute(
                """SELECT * FROM manual_delivery WHERE account=? AND work=? AND version=? AND review=? AND platform=? AND generation=?""",
                (
                    account,
                    work,
                    str(req.versionId),
                    str(req.reviewId),
                    target["platform"],
                    target["bindingGeneration"],
                ),
            ).fetchone()
            if existing:
                _require_original_target(target, existing)
                match_manifest(json.loads(existing["manifest"]), approved)
                did = existing["id"]
            else:
                did = str(uuid4())
                manifest = {
                    "deliveryId": did,
                    "accountId": account,
                    "accountName": target["displayName"],
                    "platform": target["platform"],
                    "bindingGeneration": target["bindingGeneration"],
                    "boundAtExport": target["bound"],
                    "subjectAtExport": target["subject"],
                    "workId": work,
                    "versionId": approved["versionId"],
                    "versionNumber": approved["number"],
                    "reviewId": approved["reviewId"],
                    **({"approvalScope": approved["approvalScope"], "approvalScopeId": approved["approvalScopeId"]}
                       if approved.get("approvalScope") else {}),
                    "title": approved["title"],
                    "policy": approved["policy"],
                    "action": "manual_handoff",
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                    "files": [
                        {k: f[k] for k in ("key", "name", "mime", "sha256")}
                        for f in approved["files"]
                    ],
                }
                digest = self.make_archive(manifest, approved["files"])
                db.execute(
                    "INSERT INTO manual_delivery VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        did,
                        account,
                        work,
                        str(req.versionId),
                        str(req.reviewId),
                        target["platform"],
                        target["bindingGeneration"],
                        encoded(manifest),
                        digest,
                    ),
                )
            db.execute(
                "INSERT INTO manual_delivery_command VALUES(?,?,?)",
                (str(req.commandId), payload, did),
            )
            return self.view(db, self.row(db, did, account))

    def list(self, account, work):
        with self.creatives.db() as db:
            self.tables(db)
            self.creatives.runs.owner(db, account, work)
            return [
                self.view(db, r)
                for r in db.execute(
                    "SELECT * FROM manual_delivery WHERE account=? AND work=? ORDER BY rowid DESC",
                    (account, work),
                )
            ]

    def get(self, account, did):
        with self.creatives.db() as db:
            self.tables(db)
            return self.view(db, self.row(db, did, account))

    def approved_text(self, account, did):
        with self.creatives.db() as db:
            self.tables(db)
            row = self.row(db, did, account)
            package = self.creatives.approved_package_in(
                db, account, row["work"], row["version"], row["review"]
            )
            with manual_target(self.directory, account) as target:
                _require_original_target(target, row)
            match_manifest(json.loads(row["manifest"]), package)
            body = next((item for item in package["files"] if item["key"] == "body"), None)
            if not body or sha256(body["content"]).hexdigest() != body["sha256"]:
                raise HTTPException(409, "正文与原交付清单不符，请核对交接包")
            return {"body": body["content"].decode("utf-8"), "sha256": body["sha256"]}

    def declare(self, account, did, req):
        changes = req.platformChanges.strip()
        if req.platformChanges and (not changes or req.action != "confirm"):
            raise HTTPException(422, "请在发表登记时填写实际平台改动")
        actor = req.actor.strip()
        if not actor:
            raise HTTPException(422, "请填写人工记录人")
        # Keep the exact request representation used by older handoffs and declarations.
        fields = req.model_dump(mode="json", exclude={"commandId"})
        if not req.simulation:
            fields.pop("simulation")
        payload = encoded([account, did, fields])
        with running_writer(self.directory.root), ExitStack() as guard, self.creatives.db() as db:
            self.tables(db)
            previous = self.replay(db, req.commandId, payload, account)
            if previous:
                return previous
            row = self.row(db, did, account)
            state = self.view(db, row)
            if req.platform != row["platform"]:
                raise HTTPException(409, "人工声明的目标平台与原交付不符")
            if req.action == "handoff":
                if req.simulation:
                    raise HTTPException(422, "请在登记发表时选择演练或实际发表")
                if not req.recipient.strip():
                    raise HTTPException(422, "请填写接收人")
                approved = self.creatives.approved_package_in(
                    db, account, row["work"], row["version"], row["review"]
                )
                match_manifest(json.loads(row["manifest"]), approved)
                _require_original_target(guard.enter_context(manual_target(self.directory, account)), row)
            if req.action == "handoff" and req.link.strip():
                raise HTTPException(422, "交接不产生作品链接，请在确认人工发表时填写")
            if req.action == "confirm" and state["handoffState"] != "handed_off":
                raise HTTPException(409, "请先确认这份包的交接")
            if req.action == "confirm":
                if state["manualConfirmed"] and state["simulation"] != req.simulation:
                    raise HTTPException(409, "该交付的首次声明已确定记录类型，请按原类型补记")
                if req.simulation and not state["manualConfirmed"]:
                    if has_table(db, "feedback_publication") and db.execute(
                        "SELECT 1 FROM feedback_publication WHERE delivery=?", (did,)
                    ).fetchone():
                        raise HTTPException(409, "原交付已有作品快照，不能改为演练")
                    db.execute("INSERT INTO manual_delivery_simulation(delivery) VALUES(?)", (did,))
            link = (
                specific_work_link(req.platform, req.link) if req.link.strip() else ""
            )
            if state["workLink"] and link and state["workLink"] != link:
                raise HTTPException(409, "原交付已有不同作品链接，请核查原记录")
            if req.action == "confirm" and state["workLink"] and not link:
                raise HTTPException(409, "原交付已补作品链接，不能改为待补")
            same = db.execute(
                """SELECT e.seq FROM manual_delivery_event e
                         LEFT JOIN manual_delivery_changes c ON e.seq=c.event
                         WHERE delivery=? AND action=? AND actor=? AND recipient=? AND declared_on=?
                           AND link=? AND COALESCE(c.description,'')=?""",
                (
                    did,
                    req.action,
                    actor,
                    req.recipient.strip(),
                    req.on.isoformat(),
                    link,
                    changes,
                ),
            ).fetchone()
            if not same:
                if req.action == "handoff" and not state["archiveServedAt"]:
                    raise HTTPException(409, "请先下载并核对完整 ZIP，再记录交接")
                event = db.execute(
                    """INSERT INTO manual_delivery_event(delivery,action,actor,recipient,declared_on,recorded_at,link)
                              VALUES(?,?,?,?,?,?,?)""",
                    (
                        did,
                        req.action,
                        actor,
                        req.recipient.strip(),
                        req.on.isoformat(),
                        datetime.now(timezone.utc).isoformat(),
                        link,
                    ),
                )
                if changes:
                    db.execute("INSERT INTO manual_delivery_changes VALUES(?,?)", (event.lastrowid, changes))
            db.execute(
                "INSERT INTO manual_delivery_command VALUES(?,?,?)",
                (str(req.commandId), payload, did),
            )
            return self.view(db, row)

    def checked_archive(self, account, did):
        with running_writer(self.directory.root), self.creatives.db() as db:
            self.tables(db)
            row = self.row(db, did, account)
            handed = db.execute(
                "SELECT 1 FROM manual_delivery_event WHERE delivery=? AND action='handoff'",
                (did,),
            ).fetchone()
            # A historical handoff is audit-readable under today's material rights. It cannot authorize a new handoff.
            approved = self.creatives.approved_package_in(
                db,
                account,
                row["work"],
                row["version"],
                row["review"],
                archived=bool(handed),
            )
            match_manifest(json.loads(row["manifest"]), approved)
            if not handed:
                with manual_target(self.directory, account) as target:
                    _require_original_target(target, row)
            path = self.archives / (row["digest"] + ".zip")
            rebuilt = not path.is_file() or archive_hash(path) != row["digest"]
            if rebuilt:
                self.make_archive(
                    json.loads(row["manifest"]),
                    approved["files"],
                    expected_digest=row["digest"],
                )
            return row, path, rebuilt

    def download(self, account, did, *, on_served=None):
        row, path, _ = self.checked_archive(account, did)

        def delivered():
            with running_writer(self.directory.root):
                if calendar_read_only_reason(self.directory.root):
                    return
                with self.creatives.db() as db:
                    self.tables(db)
                    db.execute(
                        "INSERT OR IGNORE INTO manual_delivery_archive_receipt VALUES(?,?,?)",
                        (did, row["digest"], datetime.now(timezone.utc).isoformat()),
                    )
                if on_served is not None:
                    on_served(row["digest"])

        return DeliveryArchiveResponse(
            path,
            media_type="application/zip",
            filename=f"{row['platform']}-{did}.zip",
            headers={"Cache-Control": "no-store"},
            background=BackgroundTask(delivered),
        )

    def repair_archive(self, account, did):
        row, _, rebuilt = self.checked_archive(account, did)
        return {"deliveryId": did, "archiveSha256": row["digest"], "rebuilt": rebuilt}


def routes(directory):
    router = APIRouter()
    store = Deliveries(directory)

    def viewer(request, expected=None):
        account = selected_account(directory, request)
        if not account or expected and account != str(expected):
            raise HTTPException(403, "请在该经营账号下操作其人工交付")
        return account

    @router.get("/api/creatives/works/{work}/manual-deliveries")
    def listing(work: UUID, request: Request):
        return store.list(viewer(request), str(work))

    @router.post("/api/creatives/works/{work}/manual-deliveries")
    def create(work: UUID, body: ExportRequest, request: Request):
        return store.create(viewer(request, body.accountId), str(work), body)

    @router.get("/api/manual-deliveries/{delivery}")
    def detail(delivery: UUID, request: Request):
        return store.get(viewer(request), str(delivery))

    @router.get("/api/manual-deliveries/{delivery}/approved-text")
    def approved_text(delivery: UUID, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return store.approved_text(viewer(request), str(delivery))

    @router.get("/api/manual-deliveries/{delivery}/archive")
    @router.head("/api/manual-deliveries/{delivery}/archive", include_in_schema=False)
    def download(delivery: UUID, request: Request):
        return store.download(viewer(request), str(delivery))

    @router.post("/api/manual-deliveries/{delivery}/archive-repair")
    def repair_archive(delivery: UUID, request: Request, response: Response):
        result = store.repair_archive(viewer(request), str(delivery))
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.post("/api/manual-deliveries/{delivery}/declarations")
    def record(delivery: UUID, body: ManualDeclaration, request: Request):
        return store.declare(viewer(request, body.accountId), str(delivery), body)

    return router
