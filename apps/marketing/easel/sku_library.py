"""Versioned SKU facts, source evidence and local material-use decisions."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image, __version__ as pillow_version
from pydantic import BaseModel, Field, model_validator

from . import asset_knowledge as knowledge, asset_batches, asset_media, asset_search, asset_templates, asset_replay
from .shared_objects import create_references, load_blob, store_blob


class Variant(BaseModel):
    sku: str = Field(min_length=1, max_length=100)
    variant: str = Field(min_length=1, max_length=100)
    fact: str = Field(min_length=1, max_length=4000)
    source: str = Field(min_length=1, max_length=500)
    expected: int = Field(default=0, ge=0)


class ReaderChange(BaseModel):
    readers: list[UUID] = Field(max_length=1000)
    expected: int = Field(ge=1)


class Revision(BaseModel):
    variant: str = Field(min_length=1, max_length=100)
    expected: int = Field(ge=1)


class Evidence(BaseModel):
    model_config = {"str_strip_whitespace": True}
    method: str = Field(default="人工标注 v1", min_length=1, max_length=160)
    certainty: Literal["推测", "已核事实"] | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    supersedes: int | None = Field(default=None, ge=1)
    baseline: knowledge.Baseline | None = None
    kind: Literal["区域标注", "转录", "OCR", "对象", "动作", "场景", "构图", "声音", "技术特征"]
    text: str = Field(min_length=1, max_length=4000)
    source: str = Field(min_length=1, max_length=500)
    coverage: str = Field(min_length=1, max_length=500)
    region: tuple[float, float, float, float] | None = None
    seconds: tuple[float, float] | None = None

    @model_validator(mode="after")
    def located(self):
        if bool(self.region) == bool(self.seconds):
            raise ValueError("请指定一组区域坐标或起止秒数")
        if self.region:
            x1, y1, x2, y2 = self.region
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError("区域需要有效的归一化矩形")
        if self.seconds:
            a, b = self.seconds
            if not (0 <= a < b < float("inf")):
                raise ValueError("时码需要有效的开始与结束时间")
        return self


@contextmanager
def connect(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(root / "sku-library.sqlite3", timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS facts(sku TEXT, variant TEXT, version INTEGER,
              fact TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(sku,variant,version));
            CREATE TABLE IF NOT EXISTS batch(id TEXT PRIMARY KEY, sealed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS blob(digest TEXT PRIMARY KEY, content BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS parse(id TEXT PRIMARY KEY, digest TEXT NOT NULL REFERENCES blob,
              model TEXT NOT NULL, parameters TEXT NOT NULL, spec TEXT NOT NULL, summary TEXT NOT NULL,
              UNIQUE(digest,model,parameters,spec));
            CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, batch TEXT REFERENCES batch, sku TEXT,
              name TEXT NOT NULL, mime TEXT NOT NULL, digest TEXT REFERENCES blob, use TEXT NOT NULL,
              source TEXT NOT NULL, parent TEXT REFERENCES asset, transform TEXT NOT NULL, revoked INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS asset_scope(asset TEXT PRIMARY KEY REFERENCES asset, owner TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS asset_acl_revision(asset TEXT PRIMARY KEY REFERENCES asset, version INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS asset_reader(asset TEXT REFERENCES asset, account TEXT, PRIMARY KEY(asset,account));
            CREATE TABLE IF NOT EXISTS revision(asset TEXT REFERENCES asset, version INTEGER, variant TEXT,
              fact_version INTEGER, PRIMARY KEY(asset,version));
            CREATE TABLE IF NOT EXISTS evidence(asset TEXT REFERENCES asset, version INTEGER, body TEXT,
              PRIMARY KEY(asset,version));
            CREATE TABLE IF NOT EXISTS event(id TEXT PRIMARY KEY, batch TEXT UNIQUE REFERENCES batch,
              kind TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS revoked_fragment(asset TEXT REFERENCES asset, version INTEGER, PRIMARY KEY(asset,version));
            CREATE TABLE IF NOT EXISTS event_clock(event TEXT PRIMARY KEY REFERENCES event(id), observed TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS use_log(id TEXT PRIMARY KEY, asset TEXT REFERENCES asset, version INTEGER,
              purpose TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        create_references(db)
        knowledge.create_tables(db)
        asset_media.setup(db)
        asset_search.setup(db)
        asset_replay.setup(db)
        asset_batches.setup(db)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db

def row(db, sql, args, message):
    result = db.execute(sql, args).fetchone()
    if not result:
        raise HTTPException(404, message)
    return result

def current(db, asset_id):
    return row(db, """SELECT a.*, r.version, r.variant, r.fact_version FROM asset a JOIN revision r
                      ON a.id=r.asset WHERE a.id=? ORDER BY r.version DESC LIMIT 1""",
               (asset_id,), "找不到素材")

def access_snapshot(db, asset_id):
    """Effective account IDs are the intersection of all explicit grants, including ancestors."""
    asset = current(db,asset_id)
    limits = None
    owner = None
    first = True
    visited = set()
    while asset:
        if asset["id"] in visited:
            raise HTTPException(409, "素材来源形成循环，请核对派生记录")
        visited.add(asset["id"])
        scope = db.execute("SELECT owner FROM asset_scope WHERE asset=?", (asset["id"],)).fetchone()
        if scope:
            if first:
                owner = scope[0]
            readers = {r[0] for r in db.execute("SELECT account FROM asset_reader WHERE asset=?", (asset["id"],))}
            readers.add(scope[0])
            limits = readers if limits is None else limits & readers
        first = False
        asset = current(db,asset["parent"]) if asset["parent"] else None
    revision=db.execute("SELECT version FROM asset_acl_revision WHERE asset=?",(asset_id,)).fetchone()
    return {"aclVersion":revision[0] if revision else 1,"visibility":"workspace" if limits is None else "accounts","owner":owner,
            "readers":sorted(limits) if limits is not None else []}


def permitted(db, asset_id, account, write=False):
    acl = access_snapshot(db,asset_id)
    if acl["visibility"] != "workspace" and (not account or str(account) not in acl["readers"]):
        raise HTTPException(403,"此账号没有素材或其来源的读取授权")
    if write and acl["owner"] and str(account) != acl["owner"]:
        raise HTTPException(403,"此素材对当前账号仅授权读取")
    return acl


def allow(db, asset_id, purpose, account=None, *, whole=True):
    """Validate the account, lineage, purpose and withdrawal state at the time of use."""
    if purpose not in {"research","production"}:
        raise HTTPException(422,"无法识别素材使用目的")
    permitted(db,asset_id,account)
    asset = current(db,asset_id)
    ancestor = asset
    while ancestor:
        if ancestor["revoked"]:
            raise HTTPException(403, "素材或其来源已撤权")
        if purpose == "production" and ancestor["use"] != "production":
            raise HTTPException(403, "仅限内部研究，禁止外发制作")
        if (whole or ancestor["id"] != asset_id) and db.execute("SELECT 1 FROM revoked_fragment WHERE asset=? LIMIT 1",(ancestor["id"],)).fetchone():
            raise HTTPException(403,"原件包含已撤回的片段")
        parent = current(db, ancestor["parent"]) if ancestor["parent"] else None
        if parent and purpose == "production":
            origin = db.execute("SELECT parent_version FROM asset_origin WHERE child=?",
                                (ancestor["id"],)).fetchone()
            if origin and origin[0] != parent["version"]:
                raise HTTPException(409, "派生文件的原件版本已变更，请核对后重新制作")
        ancestor = parent
    return asset


def verify_source_bytes(db, asset, checked=None):
    """After allow(), check each distinct object once per materialization."""
    if checked is None:
        checked = set()
    while asset:
        digest = asset["digest"]
        if digest not in checked:
            load_blob(db, "blob", digest)
            checked.add(digest)
        asset = current(db, asset["parent"]) if asset["parent"] else None


def effective_asset(db, asset, account):
    """Retain declared rights for audit while exposing the currently permitted use."""
    result = dict(asset)
    if asset["parent"] and asset["use"] == "production":
        try:
            allow(db, asset["id"], "production", account)
        except HTTPException as exc:
            if exc.status_code not in (403, 409):
                raise
            result.update(use="research", declaredUse=asset["use"], restriction=exc.detail)
    return result


def fragments(db, asset_id, purpose, account=None):
    asset=allow(db,asset_id,purpose,account,whole=False)
    return asset_search.active(asset_search.rows(db, asset_id), asset["version"])


def latest(db, sku, variant):
    return row(db, "SELECT version FROM facts WHERE sku=? AND variant=? ORDER BY version DESC LIMIT 1",
               (sku, variant), "请先登记该 SKU 和变体的事实")["version"]



def register_asset(db, *, account, asset_id, data, filename, content_type, sku, variant, batch,
                   source, use, parent, transform, visibility, authorized, planned=False):
    """Register uploaded or locally derived bytes inside the caller's SKU transaction."""
    digest = sha256(data).hexdigest()
    model, parameters, spec = f"Pillow/{pillow_version}", "header-only", "dimensions-v1"
    fact_version = latest(db, sku, variant)
    if parent:
        verify_source_bytes(db, allow(db,parent,use,account))
        parent_acl=access_snapshot(db,parent)
        if parent_acl["visibility"]=="accounts" and visibility=="workspace":
            visibility="accounts"
            authorized=set(parent_acl["readers"])
    if not planned and asset_batches.plan(db, batch):
        raise HTTPException(409, "请从批次清单登记素材")
    db.execute("INSERT OR IGNORE INTO batch(id) VALUES(?)", (batch,))
    if db.execute("SELECT sealed FROM batch WHERE id=?", (batch,)).fetchone()[0]:
        raise HTTPException(409, "批次已封口，请使用新批次")
    store_blob(db, "blob", digest, data)
    parse = db.execute("SELECT id FROM parse WHERE digest=? AND model=? AND parameters=? AND spec=?",
                       (digest, model, parameters, spec)).fetchone()
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        content_type = "audio/wav"
    mime = content_type if content_type in {"video/mp4","video/webm","audio/mpeg","audio/wav"} else "application/octet-stream"
    if not parse:
        try:
            with Image.open(BytesIO(data)) as image:
                summary = f"{image.format} {image.width} × {image.height}；未解析文字、主体或动作"
        except (OSError, Image.DecompressionBombError):
            summary = "缺少可识别图像尺寸；文字、主体、动作与时码待标注"
        db.execute("INSERT INTO parse VALUES(?,?,?,?,?,?)", (str(uuid4()), digest, model, parameters, spec, summary))
    summary = db.execute("SELECT summary FROM parse WHERE digest=? AND model=? AND parameters=? AND spec=?",
                         (digest, model, parameters, spec)).fetchone()[0]
    mime = {"PNG":"image/png","JPEG":"image/jpeg","GIF":"image/gif","WEBP":"image/webp"}.get(summary.split()[0], mime)
    db.execute("INSERT INTO asset VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (asset_id, batch, sku, Path(filename or "原件").name, mime, digest, use, source, parent or None, transform))
    db.execute("INSERT INTO revision VALUES(?,?,?,?)", (asset_id, 1, variant, fact_version))
    if parent:
        db.execute("INSERT INTO asset_origin VALUES(?,?)", (asset_id,current(db,parent)["version"]))
    if visibility=="accounts":
        db.execute("INSERT INTO asset_scope VALUES(?,?)",(asset_id,account))
        db.executemany("INSERT INTO asset_reader VALUES(?,?)",((asset_id,x) for x in authorized))


def routes(directory):
    from .operating_accounts_api import selected_account, sessions, token_digest
    from .operating_accounts import AccountDirectory
    if isinstance(directory, Path):
        root=directory
        directory=AccountDirectory(root)
        directory.root=root
    else:
        root=directory.root

    def viewer(request):
        return selected_account(directory,request)

    router = APIRouter(prefix="/api/sku-library")

    @router.post("/analysis-replays")
    def replay_analysis(request: Request, plan: asset_replay.Plan):
        return asset_replay.replay(directory, request, plan)

    @router.post("/index-choice")
    def index_choice(request: Request, command: asset_search.Change):
        with knowledge.scope(directory, request, command) as (db, account, generation):
            return asset_search.change(db, account, generation, command)

    @router.get("")
    def list_items(request: Request, response: Response, q: str = Query("", max_length=240)):
        response.headers["Cache-Control"] = "no-store"
        terms = asset_search.words(q)
        with knowledge.scope(directory,request) as (db,account,generation):
            visible=[]
            for item in db.execute("SELECT id FROM asset ORDER BY rowid DESC"):
                try:
                    acl=permitted(db,item[0],account)
                except HTTPException:
                    continue
                asset=effective_asset(db,current(db,item[0]),account)
                labels=[]
                anchors=[]
                decisions=[]
                try:
                    allow(db,item[0],"research",account)
                    if terms:
                        found = asset_search.lookup(db, asset, account, generation, terms, None)
                        entries = found.pop("fragments")
                        asset["search"] = found
                        ratings = found["purposes"]
                    else:
                        entries = fragments(db,item[0],"research",account)
                        ratings = knowledge.assessments(db,item[0],account,generation)
                    for entry in entries:
                        labels.append(entry["kind"]+" · "+entry["text"])
                        anchors.append({key: entry.get(key) for key in ("version","seconds","region")})
                    decisions=[f'{x["purpose"]} · {x["decision"]}' for x in ratings]
                except HTTPException as error:
                    if error.status_code!=403:
                        raise
                    asset["revoked"]=1
                if not asset["revoked"]:
                    measured=asset_media.measurement(db,asset["digest"])
                    asset["measurement"]=measured["summary"] if measured else None
                    asset["accessVersion"]=knowledge.access_version(db,asset)
                    asset["analysisError"]=None if measured else asset_media.failure(db,item[0])
                if terms and not labels and not decisions and not asset_search.matches(
                    terms, *(asset.get(key) for key in ("sku","variant","name","source","batch","transform","measurement"))
                ):
                    continue
                visible.append({**asset,**acl,"labels":labels,"anchors":anchors,"decisions":decisions})
            batches={asset["batch"] for asset in visible}
            return {
                "facts": [dict(x) for x in db.execute("SELECT * FROM facts ORDER BY sku,variant,version DESC")],
                "replays":asset_replay.recent(db, account, generation),
                "indexChoice":asset_search.choice(db, account, generation),
                "assets":visible,"viewer":account,"generation":generation,
                "batches": asset_batches.batches(db, batches, account, generation),
            }

    @router.get("/assets/{asset_id}/neighbors")
    def neighbors(
        asset_id: str, request: Request, response: Response,
        mode: Literal["picture", "evidence"], usage: Literal["production", "research"],
        assetVersion: int = Query(ge=1), accessVersion: str = Query(pattern="^[0-9a-f]{64}$"),
        accountId: str = Query(max_length=128), bindingGeneration: int | None = Query(None, ge=0),
        sameVariant: bool = False, fragment: int | None = Query(None, ge=1),
        cursor: str = Query("", max_length=64),
    ):
        from . import asset_retrieval
        from .operating_accounts_api import selected_scope

        if any(key in request.headers for key in ("X-Editorial-Grant", "X-Flow-Grant")):
            raise HTTPException(403, "单次委托不提供素材库浏览权限")
        response.headers["Cache-Control"] = "private, no-store"
        selection = asset_retrieval.Query(
            asset=asset_id, version=assetVersion, access=accessVersion, viewer=accountId or None,
            generation=bindingGeneration, mode=mode, usage=usage, same_variant=sameVariant,
            fragment=fragment, cursor=cursor,
        )
        return asset_retrieval.compare(directory.root, selection, lambda: selected_scope(directory.root, request))

    @router.get("/assets/{asset_id}/thumbnail", response_class=Response)
    def thumbnail(
        asset_id: str, request: Request,
        assetVersion: int = Query(ge=1), accessVersion: str = Query(pattern="^[0-9a-f]{64}$"),
        accountId: str = Query(max_length=128), bindingGeneration: int | None = Query(None, ge=0),
    ):
        from . import asset_retrieval
        from .operating_accounts_api import selected_scope

        if any(key in request.headers for key in ("X-Editorial-Grant", "X-Flow-Grant")):
            raise HTTPException(403, "单次委托不提供素材库浏览权限")
        query = asset_retrieval.Query(
            asset=asset_id, version=assetVersion, access=accessVersion, viewer=accountId or None,
            generation=bindingGeneration, mode="picture", usage="research", same_variant=False,
        )
        content = asset_retrieval.thumbnail(directory.root, query, lambda: selected_scope(directory.root, request))
        return Response(content, media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @router.post("/facts")
    def save_fact(fact: Variant):
        with connect(root) as db:
            version = db.execute("SELECT COALESCE(MAX(version),0) FROM facts WHERE sku=? AND variant=?",
                                 (fact.sku, fact.variant)).fetchone()[0]
            if version != fact.expected:
                raise HTTPException(409, "事实版本已变更，请刷新后重试")
            db.execute("INSERT INTO facts VALUES(?,?,?,?,?)",
                       (fact.sku, fact.variant, version + 1, fact.fact, fact.source))
            return {"version": version + 1}

    @router.post("/batches")
    def prepare(request: Request, manifest: asset_batches.Manifest):
        for reader in manifest.fields.readers:
            directory.get(str(reader))
        with knowledge.scope(directory, request, manifest) as (db, account, generation):
            return asset_batches.prepare(db, manifest, account, generation)

    @router.post("/assets")
    def upload(request: Request, file: UploadFile = File(), sku: str = Form(), variant: str = Form(), batch: str = Form(),
               source: str = Form(), use: Literal["research", "production"] = Form(),
               parent: str = Form(""), transform: str = Form(""),
               visibility: Literal["workspace","accounts"] = Form("workspace"), readers: str = Form("[]"),
               commandId: UUID | None = Form(None),
               ownerAccountId: UUID | None = Form(None), bindingGeneration: int | None = Form(None, ge=0)):
        if not all(value.strip() for value in [sku, variant, batch, source]) or len(batch) > 120:
            raise HTTPException(422, "请填写变体、批次与来源")
        data = file.file.read(32 * 1024 * 1024 + 1)
        if not data or len(data) > 32 * 1024 * 1024:
            raise HTTPException(422, "请选择 32 MiB 以内的非空素材")
        if bool(parent) != bool(transform.strip()):
            raise HTTPException(422, "派生稿必须同时登记原件与变换")
        try:
            parsed=json.loads(readers)
            if not isinstance(parsed, list) or len(parsed) > 1000:
                raise ValueError
            authorized={str(UUID(value)) for value in parsed}
        except (ValueError,TypeError,AttributeError):
            raise HTTPException(422,"授权读者必须是经营账号 ID 列表") from None
        if visibility=="workspace" and authorized:
            raise HTTPException(422,"按账号授权时请选择指定账号范围")
        for reader in authorized:
            directory.get(reader)
        asset_id = str(uuid4())
        # The cookie can be invalidated while the multipart body is in flight.
        # Hold selection and binding stable through the SKU transaction's commit.
        with directory.db() as accounts:
            if visibility == "accounts" or parent or commandId:
                sessions(accounts)
                accounts.execute("BEGIN IMMEDIATE")
            with connect(root) as db:
                private = visibility == "accounts" or (parent and access_snapshot(db, parent)["visibility"] == "accounts")
                account = None
                if private or commandId:
                    selected = accounts.execute(
                        """SELECT a.id, a.generation FROM account_session s
                           JOIN account a ON a.id=s.account_id WHERE s.handle=?""",
                        (token_digest(request),),
                    ).fetchone()
                    if private and not selected:
                        raise HTTPException(403, "请先选择素材所属经营账号")
                    if (tuple(selected) if selected else (None,None)) != (str(ownerAccountId) if ownerAccountId else None,bindingGeneration):
                        raise HTTPException(409, "素材所属账号或绑定已变化，请切回原账号并重新核对授权")
                    account = selected["id"] if selected else None
                planned = asset_batches.check_slot(db, batch, commandId, account, bindingGeneration, {
                    "sku": sku, "variant": variant, "source": source, "use": use, "parent": parent,
                    "transform": transform, "visibility": visibility, "readers": sorted(authorized),
                })
                if commandId:
                    signature=knowledge.digest(["intake",account,bindingGeneration,sku,variant,batch,source,use,
                        parent,transform,visibility,sorted(authorized),sha256(data).hexdigest()])
                    previous=db.execute("SELECT * FROM asset_command WHERE id=?",(str(commandId),)).fetchone()
                    if previous and previous["signature"]!=signature:
                        raise HTTPException(409,"该入库操作已用于另一项内容")
                    same=db.execute("SELECT asset FROM asset_intake WHERE signature=?",(signature,)).fetchone()
                    if previous and (not same or json.loads(previous["receipt"])["id"] != same["asset"]):
                        raise HTTPException(409, "入库回执与原件记录不符，请核对原操作")
                    if same:
                        original = allow(db, same["asset"], use, account)
                        if original["digest"] != sha256(data).hexdigest():
                            raise HTTPException(409, "批次中的原件摘要已变化，请核对原操作")
                        verify_source_bytes(db, original)
                        if not previous:
                            acl = access_snapshot(db, same["asset"])
                            if original["variant"] != variant or acl["aclVersion"] != 1:
                                raise HTTPException(409, "同批素材的变体或读取范围已变更，请核对原件或使用新批次")
                        receipt={"id":same["asset"],"reused":True}
                        db.execute("INSERT OR IGNORE INTO asset_command VALUES(?,?,?)",
                                   (str(commandId),signature,json.dumps(receipt)))
                        if planned:
                            asset_batches.received(db, commandId, same["asset"], batch, account, bindingGeneration)
                        return json.loads(previous["receipt"]) if previous else receipt
                register_asset(db, account=account, asset_id=asset_id, data=data, filename=file.filename,
                               content_type=file.content_type, sku=sku, variant=variant, batch=batch,
                               source=source, use=use, parent=parent, transform=transform,
                               visibility=visibility, authorized=authorized, planned=planned)
                if commandId:
                    db.execute("INSERT INTO asset_intake VALUES(?,?)",(signature,asset_id))
                    db.execute("INSERT INTO asset_command VALUES(?,?,?)",
                               (str(commandId),signature,json.dumps({"id":asset_id})))
                    if planned:
                        asset_batches.received(db, commandId, asset_id, batch, account, bindingGeneration)
        return {"id": asset_id}

    @router.post("/assets/{asset_id}/template")
    def apply_template(request: Request, asset_id: str, change: asset_templates.Apply | asset_templates.Frame):
        return asset_templates.apply(directory, request, asset_id, change)

    @router.post("/assets/{asset_id}/inspect")
    def inspect_asset(request: Request,asset_id: str,baseline: knowledge.Baseline):
        return asset_media.inspect(directory,request,asset_id,baseline)

    @router.post("/assets/{asset_id}/reanalyze")
    def reanalyze_asset(request: Request, asset_id: str, baseline: knowledge.Baseline):
        return asset_media.reanalyze(directory, request, asset_id, baseline)

    @router.post("/assets/{asset_id}/scope")
    def change_scope(request: Request,asset_id: str, change: ReaderChange):
        account=viewer(request)
        ids={str(value) for value in change.readers}
        for reader in ids:
            directory.get(reader)
        with connect(root) as db:
            acl=permitted(db,asset_id,account,write=True)
            if not account or acl["owner"]!=account:
                raise HTTPException(403,"仅指定范围素材的所属账号可以修改读者")
            if acl["aclVersion"]!=change.expected:
                raise HTTPException(409,"素材许可已变更，请刷新")
            db.execute("DELETE FROM asset_reader WHERE asset=?",(asset_id,))
            db.executemany("INSERT INTO asset_reader VALUES(?,?)",((asset_id,x) for x in ids))
            db.execute("INSERT OR REPLACE INTO asset_acl_revision VALUES(?,?)",(asset_id,change.expected+1))
            return access_snapshot(db,asset_id)

    @router.post("/assets/{asset_id}/correct")
    def correct(request: Request, asset_id: str, change: Revision):
        account=viewer(request)
        with connect(root) as db:
            permitted(db,asset_id,account,write=True)
            asset = allow(db, asset_id, "research", account)
            if asset["version"] != change.expected:
                raise HTTPException(409, "素材版本冲突，请刷新后重试")
            fact_version = latest(db, asset["sku"], change.variant)
            db.execute("INSERT INTO revision VALUES(?,?,?,?)", (asset_id, change.expected + 1, change.variant, fact_version))
            return {"version": change.expected + 1}

    @router.post("/assets/{asset_id}/revoke")
    def revoke(request: Request, asset_id: str):
        account=viewer(request)
        with connect(root) as db:
            permitted(db,asset_id,account,write=True)
            current(db, asset_id)
            db.execute("UPDATE asset SET revoked=1 WHERE id=?", (asset_id,))
            return {"revoked": True}

    @router.post("/assets/{asset_id}/adopt")
    def adopt(request: Request, asset_id: str, choice: knowledge.Adoption | None = None):
        with knowledge.scope(directory, request, choice) as (db, account, generation):
            asset = allow(db, asset_id, "production", account)
            legacy_request = choice is None
            if legacy_request and account:
                choice = knowledge.Adoption(
                    commandId=uuid4(), accountId=account, bindingGeneration=generation,
                    assetVersion=asset["version"], accessVersion=knowledge.access_version(db, asset),
                )

            def save():
                verify_source_bytes(db, asset)
                measured = asset_media.measurement(db, asset["digest"])
                if not measured and asset_media.failure(db, asset_id):
                    raise HTTPException(409, "原件分析失败，请修复后再选用")
                fragment = choice.fragment if choice else None
                if fragment is not None:
                    if not account:
                        raise HTTPException(403, "请先选择经营账号")
                    anchor = next((f for f in fragments(db, asset_id, "production", account)
                                   if f["version"] == fragment), None)
                    if not anchor:
                        raise HTTPException(409, "所选标注已失效，请重新定位")
                    if not measured:
                        raise HTTPException(409, "请先完成原件技术分析")
                    if anchor.get("seconds"):
                        if anchor["seconds"][1] > measured.get("duration", 0) + 0.001:
                            raise HTTPException(409, "片段超出实测时长，请纠正标注")
                    elif measured["kind"] == "audio":
                        raise HTTPException(409, "音频请按起止秒数标注")
                receipt = str(choice.commandId if choice else uuid4())
                db.execute("INSERT INTO use_log(id,asset,version,purpose) VALUES(?,?,?,?)",
                           (receipt, asset_id, asset["version"], "production"))
                if not choice:
                    return {"receipt": receipt}
                return {"receipt": receipt, "accountId": account, "bindingGeneration": generation,
                        "assetVersion": asset["version"], "fragment": fragment,
                        "accessVersion": choice.accessVersion}

            if choice:
                result = knowledge.commit(db, asset, choice, choice, save)
                return {"receipt": result["receipt"]} if legacy_request else result
            return save()

    def read_original(request: Request, asset_id: str):
        account=viewer(request)
        with connect(root) as db:
            asset = allow(db, asset_id, "research", account)
            return asset, load_blob(db, "blob", asset["digest"])

    @router.get("/assets/{asset_id}/original")
    def original(request: Request, asset_id: str):
        asset, data = read_original(request, asset_id)
        if asset["mime"].startswith(("video/", "audio/")):
            from .media_tasks import artifact_response

            response = artifact_response(BytesIO(data), len(data), asset["name"], request.headers.get("range", ""))
            response.headers["Content-Type"] = asset["mime"]
            return response
        return Response(data, media_type=asset["mime"], headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    @router.get("/assets/{asset_id}/original-integrity")
    def original_integrity(request: Request, asset_id: str):
        asset, _ = read_original(request, asset_id)
        return JSONResponse({"assetId": asset_id, "digest": asset["digest"]}, headers={"Cache-Control": "no-store"})

    @router.post("/assets/{asset_id}/evidence")
    def annotate(request: Request, asset_id: str, evidence: Evidence):
        with knowledge.scope(directory,request,evidence.baseline) as (db,account,_):
            permitted(db,asset_id,account,write=True)
            asset=allow(db,asset_id,"research",account)
            def save():
                verify_source_bytes(db, asset)
                if evidence.seconds:
                    measured=asset_media.measurement(db,asset["digest"])
                    if measured and ("duration" not in measured or evidence.seconds[1] > measured["duration"] + 0.001):
                        raise HTTPException(422,"时码超出实测媒体范围，请核对起止时间")
                if evidence.supersedes:
                    if not evidence.baseline:
                        raise HTTPException(422,"纠正标注需要提供原版本和操作编号")
                    if not any(f["version"]==evidence.supersedes for f in fragments(db,asset_id,"research",account)):
                        raise HTTPException(409,"原标注已变更，请核对最新标注后重试")
                next_version=db.execute("SELECT COALESCE(MAX(version),0)+1 FROM evidence WHERE asset=?",(asset_id,)).fetchone()[0]
                body={**evidence.model_dump(exclude={"baseline"}),"asset_version":asset["version"]}
                if evidence.baseline:
                    body["commandId"]=str(evidence.baseline.commandId)
                db.execute("INSERT INTO evidence VALUES(?,?,?)",(asset_id,next_version,json.dumps(body,ensure_ascii=False)))
                return {"version":next_version}
            if evidence.baseline:
                return knowledge.commit(db,asset,evidence.baseline,evidence,save)
            return save()

    @router.post("/assets/{asset_id}/assessments")
    def assess(request: Request,asset_id: str,change: knowledge.Assessment):
        with knowledge.scope(directory,request,change) as (db,account,_):
            return knowledge.evaluate(db,asset_id,account,change)

    @router.post("/assets/{asset_id}/evidence/{version}/revoke")
    def revoke_fragment(request: Request, asset_id: str, version: int):
        account=viewer(request)
        with connect(root) as db:
            permitted(db,asset_id,account,write=True)
            row(db, "SELECT version FROM evidence WHERE asset=? AND version=?", (asset_id,version), "片段不存在")
            # Withdrawal covers the entire correction chain, including the old coordinates.
            chain={version}
            links=[(v,json.loads(body).get("supersedes")) for v,body in db.execute("SELECT version,body FROM evidence WHERE asset=?",(asset_id,))]
            links.sort()
            for pairs in (reversed(links),links):
                for new,old in pairs:
                    if old and (old in chain or new in chain):
                        chain.update((new,old))
            db.executemany("INSERT OR IGNORE INTO revoked_fragment VALUES(?,?)", ((asset_id,v) for v in chain))
            return {"assetId":asset_id,"version":version,"revoked":True}

    @router.get("/assets/{asset_id}")
    def detail(request: Request, asset_id: str):
        with knowledge.scope(directory,request) as (db,account,generation):
            acl=permitted(db,asset_id,account)
            asset = current(db, asset_id)
            try:
                allow(db, asset_id, "research", account)
                readable = True
            except HTTPException:
                readable = False
            try:
                context_allowed=bool(allow(db,asset_id,"research",account,whole=False))
            except HTTPException:
                context_allowed=False
            valid=fragments(db,asset_id,"research",account) if context_allowed else []
            active={f["version"] for f in valid}
            history=[{"version":v,**json.loads(body)} for v,body in db.execute(
                "SELECT version,body FROM evidence WHERE asset=? ORDER BY version DESC",(asset_id,)) if v not in active] if readable else []
            return {"viewer":account,"generation":generation,"accessVersion":knowledge.access_version(db,asset),
                    "lineage":knowledge.lineage(db,asset,account),
                    "works":knowledge.creative_uses(root,asset_id,account),
                    "assessments":knowledge.assessments(db,asset_id,account,generation,history=True) if readable else [],
                    "measurement":asset_media.measurement(db,asset["digest"]) if readable else None,
                    "analysisError":asset_media.failure(db,asset_id) if readable else None,
                    "rechecks":asset_media.history(db,asset_id,account,generation) if readable else [],
                    "indexVersion":asset_search.version(db,asset,account,generation) if readable else None,
                    "history":history,"asset": {**effective_asset(db,asset,account),**acl}, "readable": readable, "writable": not acl["owner"] or acl["owner"]==account,
                    "revisions": [dict(x) for x in db.execute("SELECT * FROM revision WHERE asset=? ORDER BY version", (asset_id,))],
                    "uses":knowledge.uses(db,asset,account,generation,active,readable),
                    "analysis": [dict(x) for x in db.execute("SELECT * FROM parse WHERE digest=?", (asset["digest"],))] if readable else [],
                    "evidence":valid}

    @router.post("/batches/{batch_id}/seal")
    def seal(request: Request, batch_id: str, revision: str | None = None, partial: bool = False):
        with knowledge.scope(directory, request) as (db, account, generation):
            return asset_batches.seal(db, batch_id, account, generation, revision, partial)

    @router.get("/events")
    def events(request: Request):
        account=viewer(request)
        visible=[]
        with connect(root) as db:
            for event in db.execute("SELECT * FROM event ORDER BY rowid"):
                for asset in db.execute("SELECT id FROM asset WHERE batch=?", (event["batch"],)):
                    acl=access_snapshot(db,asset[0])
                    if acl["visibility"]=="workspace" or account in acl["readers"]:
                        visible.append(dict(event))
                        break
        return visible

    return router
