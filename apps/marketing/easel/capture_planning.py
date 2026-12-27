"""Capture briefs and exclusive booking of physical samples, staff and locations."""

from contextlib import closing, contextmanager
from datetime import timezone
import json
import sqlite3
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from .account_packages import AccountPackages
from . import sku_library, capture_resources

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class Need(BaseModel):
    accountId: UUID
    workId: str = Field(default="", max_length=500)
    use: Text
    action: str = Field(default="", max_length=500)
    spec: str = Field(default="", max_length=500)
    alternative: str = Field(default="", max_length=500)
    minWidth: int = Field(default=1, ge=1, le=65535)
    minHeight: int = Field(default=1, ge=1, le=65535)
    minSeconds: float = Field(default=0, ge=0, le=86400)


class Brief(BaseModel):
    commandId: UUID
    campaignId: Text
    sku: Text
    variant: Text
    start: AwareDatetime
    deadline: AwareDatetime
    owner: Text
    reviewer: Text
    costCents: int = Field(ge=0)
    needs: list[Need] = Field(min_length=1, max_length=1000)


class LinkWork(BaseModel):
    commandId: UUID
    workId: UUID


class Booking(BaseModel):
    commandId: UUID
    revision: int = Field(ge=0)
    action: Literal["reserve", "cancel"]
    sample: str = Field(default="", max_length=500)
    person: str = Field(default="", max_length=500)
    place: str = Field(default="", max_length=500)
    resources: list[capture_resources.Use] = Field(default_factory=list, max_length=100)
    sampleReady: bool = False
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    reason: Text


def utc(value):
    return value.astimezone(timezone.utc).isoformat()


class CaptureStore:
    def __init__(self, directory):
        self.directory = directory
        self.root = directory.root

    @contextmanager
    def db(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "capture.sqlite3", timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(capture_resources.SCHEMA + """
                CREATE TABLE IF NOT EXISTS capture_followup(brief TEXT PRIMARY KEY,account TEXT,generation INTEGER,
                    source TEXT,work TEXT,simulation INTEGER);
                CREATE TABLE IF NOT EXISTS brief(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shot(id TEXT PRIMARY KEY, brief TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS booking(shot TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                    status TEXT NOT NULL, sample TEXT, person TEXT, place TEXT, start TEXT, end TEXT);
                CREATE TABLE IF NOT EXISTS history(shot TEXT, revision INTEGER, body TEXT, PRIMARY KEY(shot,revision));
                CREATE TABLE IF NOT EXISTS command(id TEXT PRIMARY KEY, payload TEXT, result TEXT);
            """)
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def execute(self, tag, request, change):
        fields = request.model_dump(mode="json")
        if isinstance(request, Booking) and not request.resources:
            fields.pop("resources")  # Preserve the prior idempotency key payload.
        payload = tag + json.dumps(fields, sort_keys=True)
        with self.db() as db:
            key = str(request.commandId)
            prior = db.execute("SELECT * FROM command WHERE id=?", (key,)).fetchone()
            if prior:
                if prior["payload"] != payload:
                    raise HTTPException(409, "同一命令已用于其他操作")
                return json.loads(prior["result"])
            result = change(db)
            db.execute(
                "INSERT INTO command VALUES(?,?,?)", (key, payload, json.dumps(result))
            )
            return result

    def references(self, sku, variant):
        path = self.root / "sku-library.sqlite3"
        if not path.exists():
            raise HTTPException(422, "请先在 SKU 素材库登记商品事实")
        with closing(
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            fact = db.execute(
                "SELECT * FROM facts WHERE sku=? AND variant=? ORDER BY version DESC LIMIT 1",
                (sku, variant),
            ).fetchone()
            if not fact:
                raise HTTPException(422, "商品变体缺少事实")
            # Candidate references only. Adoption must check current rights via the SKU library.
            refs = db.execute(
                """SELECT a.id,a.name,a.use,a.revoked,r.version FROM asset a JOIN revision r ON r.asset=a.id
                WHERE a.sku=? AND r.variant=? AND r.version=(SELECT max(version) FROM revision WHERE asset=a.id)""",
                (sku, variant),
            ).fetchall()
            return dict(fact), [
                dict(row)
                for row in refs
                if sku_library.access_snapshot(db, row["id"])["visibility"]
                == "workspace"
            ]

    def create(self, req, *, origin=None):
        def change(db):
            if req.start >= req.deadline:
                raise HTTPException(422, "拍摄窗口须早于截止时间")
            linked = [need for need in req.needs if need.workId.strip()]
            if linked:
                eligible = self.available_works(req.campaignId)
                for need in linked:
                    self.require_work(eligible, str(need.accountId), need.workId.strip())
            fact, refs = self.references(req.sku, req.variant)
            brief_id = str(uuid4())
            brief = {
                "briefId": brief_id,
                "campaignId": req.campaignId,
                "sku": req.sku,
                "variant": req.variant,
                "start": utc(req.start),
                "deadline": utc(req.deadline),
                "owner": req.owner,
                "reviewer": req.reviewer,
                "fact": fact,
                "references": refs,
                "costCents": req.costCents,
            }
            if origin:
                brief.update(followup=origin["label"],simulation=origin["simulation"])
                db.execute("INSERT INTO capture_followup VALUES(?,?,?,?,?,?)",(brief_id,origin["account"],
                    origin["generation"],origin["source"],origin["work"],origin["simulation"]))
            db.execute("INSERT INTO brief VALUES(?,?)", (brief_id, json.dumps(brief)))
            shots = {}
            packages = AccountPackages(self.directory)
            pins = {}
            seen_needs = set()
            for need in req.needs:
                specification = need.model_dump_json()
                if specification in seen_needs:
                    continue
                seen_needs.add(specification)
                need_id = str(uuid4()) if not need.workId.strip() else None
                account = str(need.accountId)
                if account not in pins:
                    pins[account] = packages.pin(account)["version"]
                requests = []
                if not need.action.strip():
                    requests.append(
                        (f"{req.variant} 变体全貌", "正面全景；变体标识完整、清晰可辨")
                    )
                requests.append(
                    (
                        need.action.strip() or f"演示：{need.use}",
                        need.spec.strip()
                        or f"分步记录动作前后；以 {fact['fact']} 核对变体",
                    )
                )
                for key in requests:
                    shot = shots.setdefault(
                        (*key, need.minWidth, need.minHeight, need.minSeconds),
                        {
                            "action": key[0],
                            "spec": key[1],
                            "minWidth": need.minWidth,
                            "minHeight": need.minHeight,
                            "minSeconds": need.minSeconds,
                            "beneficiaries": [],
                        },
                    )
                    use = {
                        "accountId": account,
                        "workId": need.workId.strip(),
                        **({"needId": need_id} if need_id else {}),
                        "use": need.use,
                        "packageVersion": pins[account],
                        "alternative": need.alternative.strip()
                        or "若无法拍摄，可先用已核使用权的同变体镜头；缺项保留待补拍",
                    }
                    if use not in shot["beneficiaries"]:
                        shot["beneficiaries"].append(use)
            for shot in shots.values():
                sid = str(uuid4())
                if origin:
                    shot.update(simulation=origin["simulation"],followup=origin["label"])
                shot.update(
                    shotId=sid,
                    briefId=brief_id,
                    sku=req.sku,
                    variant=req.variant,
                    campaignId=req.campaignId,
                    deadline=brief["deadline"],
                    owner=req.owner,
                    reviewer=req.reviewer,
                )
                db.execute(
                    "INSERT INTO shot VALUES(?,?,?)", (sid, brief_id, json.dumps(shot))
                )
            return {**brief, "shots": list(shots.values())}

        return self.execute("brief" if not origin else "followup:"+origin["source"], req, change)

    @staticmethod
    def shot(db, sid):
        row = db.execute("SELECT body FROM shot WHERE id=?", (sid,)).fetchone()
        if not row:
            raise HTTPException(404, "镜头不存在")
        booking = db.execute("SELECT * FROM booking WHERE shot=?", (sid,)).fetchone()
        history = db.execute(
            "SELECT body FROM history WHERE shot=? ORDER BY revision", (sid,)
        ).fetchall()
        resources = capture_resources.held(db, sid)
        accepted = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_receipt'").fetchone()
                        and db.execute("SELECT 1 FROM capture_receipt WHERE shot=? AND accepted=1", (sid,)).fetchone())
        return {
            **json.loads(row[0]),
            "accepted": accepted,
            "resources": resources,
            "requiresReview": bool(booking and booking["status"]=="reserved" and (
                booking["end"] <= capture_resources.now() or any(
                    item["current"] != item["revision"] or item["availability"] != "available"
                    for item in resources))),
            "booking": dict(booking) if booking else None,
            "history": [json.loads(r[0]) for r in history],
        }

    def available_works(self, campaign):
        path = self.root / "signals.sqlite3"
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='allocation_work'").fetchone():
                return []
            return [dict(row) for row in db.execute(
                """SELECT w.id,w.account,w.state,r.title FROM allocation_work w
                   JOIN work_ref r ON r.id=w.id WHERE r.campaign=? ORDER BY w.rowid""", (campaign,))]

    @staticmethod
    def require_work(eligible, account, work_id):
        if not any(w["id"] == work_id and w["account"] == account for w in eligible):
            raise HTTPException(409, "受益工作须来自同一活动及经营账号")

    def link_work(self, brief_id, need_id, req):
        def change(db):
            rows = db.execute("SELECT id, body FROM shot WHERE brief=?", (brief_id,)).fetchall()
            matched = []
            for row in rows:
                shot = json.loads(row["body"])
                for use in shot["beneficiaries"]:
                    if use.get("needId") == need_id:
                        matched.append((shot, use))
            if not matched:
                raise HTTPException(404, "当前拍摄单没有这条需求")
            work_id = str(req.workId)
            account = matched[0][1]["accountId"]
            eligible = self.available_works(matched[0][0]["campaignId"])
            self.require_work(eligible, account, work_id)
            for shot, use in matched:
                if use["workId"] and use["workId"] != work_id:
                    raise HTTPException(409, "该需求已关联其他工作")
                use["workId"] = work_id
                db.execute("UPDATE shot SET body=? WHERE id=?", (json.dumps(shot), shot["shotId"]))
            return {"needId": need_id, "workId": work_id, "shotIds": [s["shotId"] for s, _ in matched]}
        return self.execute(f"link:{brief_id}:{need_id}", req, change)

    def book(self, sid, req):
        def change(db):
            shot = self.shot(db, sid)
            prior = shot["booking"]
            if req.revision != (prior["revision"] if prior else 0):
                raise HTTPException(409, "预约版本已变化，请刷新")
            if shot["accepted"] and req.action != "cancel":
                raise HTTPException(409, "镜头已验收，不再接受新预约")
            db.execute("DELETE FROM resource_use WHERE shot=?", (sid,))
            kind = "cancelled" if req.action == "cancel" else "reserved"
            if req.action == "cancel":
                if not prior or prior["status"] != "reserved":
                    raise HTTPException(409, "没有可取消的预约")
                sample, person, place, start, end = (
                    prior[k] for k in ("sample", "person", "place", "start", "end")
                )
            else:
                if not (req.sampleReady and req.start and req.end):
                    raise HTTPException(422, "请确认样品实物到位，并指定拍摄时间")
                start, end = utc(req.start), utc(req.end)
                brief = json.loads(
                    db.execute(
                        "SELECT body FROM brief WHERE id=?", (shot["briefId"],)
                    ).fetchone()[0]
                )
                if not (brief["start"] <= start < end <= brief["deadline"]):
                    raise HTTPException(422, "预约时间须落在拍摄窗口内")
                names = {k:getattr(req,k).strip() for k in ("sample","person","place")}
                capture_resources.reserve(db, shot, req.resources, start, end, names)
                if not all(names.values()):
                    raise HTTPException(422, "请选择样品、人员及场地")
                sample,person,place = names["sample"],names["person"],names["place"]
            version = req.revision + 1
            db.execute(
                "INSERT OR REPLACE INTO booking VALUES(?,?,?,?,?,?,?,?)",
                (sid, version, kind, sample, person, place, start, end),
            )
            entry = {**req.model_dump(mode="json"), "revision":version,"status":kind,
                     "sample":sample,"person":person,"place":place,"start":start,"end":end,
                     "instances":capture_resources.held(db,sid) if kind=="reserved" else shot["resources"]}
            db.execute(
                "INSERT INTO history VALUES(?,?,?)", (sid, version, json.dumps(entry))
            )
            return self.shot(db, sid)

        return self.execute(sid, req, change)


def routes(directory):
    store = CaptureStore(directory)
    router = APIRouter(prefix="/api/capture")

    from . import capture_followups
    capture_followups.register(router,store)

    @router.get("/resources")
    def resources():
        with store.db() as db:
            return capture_resources.catalogue(db)

    @router.post("/resources")
    def register_resource(req: capture_resources.Resource):
        return capture_resources.change_resource(store,req)

    @router.get("/briefs")
    def briefs():
        with store.db() as db:
            return [
                {
                    **json.loads(row["body"]),
                    "shots": [
                        store.shot(db, shot[0])
                        for shot in db.execute(
                            "SELECT id FROM shot WHERE brief=? ORDER BY rowid",
                            (row["id"],),
                        )
                    ],
                }
                for row in db.execute("SELECT * FROM brief ORDER BY rowid DESC")
            ]

    @router.get("/briefs/{bid}/work-options")
    def work_options(bid: UUID):
        with store.db() as db:
            row = db.execute("SELECT body FROM brief WHERE id=?", (str(bid),)).fetchone()
            if not row:
                raise HTTPException(404, "拍摄单不存在")
            return store.available_works(json.loads(row[0])["campaignId"])

    @router.post("/briefs")
    def create(req: Brief):
        return store.create(req)

    @router.get("/shots/{sid}")
    def shot(sid: UUID):
        with store.db() as db:
            return store.shot(db, str(sid))

    @router.post("/shots/{sid}/booking")
    def booking(sid: UUID, req: Booking):
        return store.book(str(sid), req)

    return router
