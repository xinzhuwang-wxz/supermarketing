"""Materialize the inputs actually consumed by a node, under current account and rights."""
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
import json
import sqlite3
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import asset_knowledge, asset_retrieval, asset_search, node_memory, sku_library as sku, style_references
from .account_packages import AccountPackages

Purpose = Literal["routing", "research", "production", "review", "evaluation", "outbound"]
NODE_FIELDS = {
    "routing": ("positioning", "audience", "productUse", "limit"),
    "research": ("positioning", "productUse", "audience", "examples", "counterexamples"),
    "production": ("visual", "voice", "productUse", "rules", "examples", "preferences", "delivery", "counterexamples"),
    "review": ("visual", "voice", "deliveryScope", "handoff", "rules", "counterexamples", "delivery", "limit"),
    "evaluation": ("measurement", "feedbackMode", "reconcile", "audience", "examples", "counterexamples", "delivery"),
    "outbound": ("rules", "delivery", "limit"),
}


class SupportingAsset(BaseModel):
    assetId: UUID
    fragments: list[int] = Field(default_factory=list, max_length=100)
    comparison: asset_retrieval.Comparison | None = None


class NodeInput(BaseModel):
    commandId: UUID
    flowId: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    workId: str = Field(min_length=1, max_length=180)
    branch: str = Field(min_length=1, max_length=180)
    purpose: Purpose
    assetId: UUID
    fragments: list[int] = Field(default_factory=list, max_length=100)
    packageVersion: int | None = Field(default=None, ge=0)
    query: str = Field(default="", max_length=240)
    memoryBudget: int = Field(default=12, ge=0, le=50)
    bindingGeneration: int | None = Field(default=None, ge=0)
    supportingAssets: list[SupportingAsset] = Field(default_factory=list, max_length=16)


class FragmentUse(BaseModel):
    bindingGeneration: int = Field(ge=0)


class MemoryInput(BaseModel):
    flowId: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    commandId: UUID | None = None
    bindingGeneration: int | None = Field(default=None, ge=0)
    text: str = Field(min_length=1, max_length=4000)
    start: datetime
    end: datetime


class NodeContext:
    def __init__(self, accounts):
        self.packages = AccountPackages(accounts)
        self.root = accounts.root

    def columns(self, account):
        path = self.root / "skills-flow.sqlite3"
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT id, json_extract(body, '$.name') FROM objects WHERE account=? AND kind='flow' ORDER BY updated DESC",
                (account,),
            )
            return [{"id": key, "name": name} for key, name in rows]

    def check_column(self, account, flow):
        if flow and not any(row["id"] == flow for row in self.columns(account)):
            raise HTTPException(409, "请重新选择本号栏目")

    @contextmanager
    def db(self):
        with sku.connect(self.root) as db:
            db.execute("ATTACH DATABASE ? AS directory", (str(self.root / "accounts.sqlite3"),))
            db.execute("""CREATE TABLE IF NOT EXISTS node_memory(
                id TEXT PRIMARY KEY, account TEXT NOT NULL, text TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS node_manifest(
                id TEXT PRIMARY KEY, account TEXT NOT NULL, work TEXT NOT NULL, branch TEXT NOT NULL,
                purpose TEXT NOT NULL, asset TEXT NOT NULL, package INTEGER NOT NULL, command TEXT UNIQUE NOT NULL,
                signature TEXT NOT NULL, refs TEXT NOT NULL, gaps TEXT NOT NULL, finished INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS node_egress_check(
                id TEXT PRIMARY KEY, manifest TEXT NOT NULL REFERENCES node_manifest(id), checked REAL NOT NULL, gaps TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS node_manifest_account ON node_manifest(account, work, branch)")
            node_memory.ensure(db)
            yield db

    @staticmethod
    def ref(kind, key, version, field, owner):
        return dict(kind=kind, key=key, version=version, field=field, owner=owner)

    @staticmethod
    def read(db, item, account, purpose, *, checked=None, scoped=()):
        """Read precisely one named field; callers retain references, never plaintext caches."""
        typ, key, version = item["kind"], item["key"], item["version"]
        field = item["field"]
        if typ == "style":
            reference = item["styleReference"]
            asset = style_references.allowed_asset(db, account, reference)
            if reference["step"] == "example":
                from . import package_examples

                package_examples.check_generation(reference, node_memory.generation(db, account))
                sku.verify_source_bytes(db, asset, checked)
                return package_examples.instruction(db, asset, reference)
            return json.dumps(reference, sort_keys=True)
        if typ == "package":
            if field not in NODE_FIELDS[purpose]:
                raise HTTPException(403, "此账号包字段未获当前节点用途授权")
            if key != account:
                raise HTTPException(403, "账号包不属于当前账号")
            from .package_releases import verify_package_field
            verify_package_field(db,account,version,field)
            body = sku.row(db, "SELECT body FROM directory.package_version WHERE account=? AND version=?",
                           (account,version), "固定账号包不存在")
            return json.loads(body[0]).get(field, "")
        if typ == "memory":
            return node_memory.read(db, account, item, purpose)
        if typ == "assessment":
            if purpose == "outbound":
                raise HTTPException(403, "账号评价仅限内部使用")
            sku.verify_source_bytes(db, sku.allow(db, key, "research", account), checked)
            ratings = asset_knowledge.assessments(db, key, account, node_memory.generation(db, account))
            rating = next((r for r in ratings if r["commandId"] == item["assessmentId"]), None)
            if not rating:
                raise HTTPException(409, "素材用途评价已变化，请重新核对")
            return " · ".join(rating[k] for k in ("purpose", "dimension", "decision", "scope", "reason", "evidence"))
        if typ == "brand":
            if purpose=="outbound":
                raise HTTPException(403,"共享品牌事实仅获账号读取授权")
            fact = sku.row(db, """SELECT f.text FROM directory.package_fact f JOIN directory.package_fact_grant g
                           ON g.fact=f.id WHERE f.id=? AND g.account=?""", (key,account), "共享事实未授权")
            return fact[0]
        # SKU facts can be shared independently of a reference image's production rights.
        if typ == "fact":
            if purpose=="outbound":
                if not item.get("sourceAsset"):
                    raise HTTPException(403,"缺少 SKU 对外用途依据")
                sku.allow(db,item["sourceAsset"],"production",account,whole=False)
            product, variant = json.loads(key)
            if sku.latest(db,product,variant) != version:
                raise HTTPException(409, "SKU 事实已纠正")
            return sku.row(db,"SELECT fact FROM facts WHERE sku=? AND variant=? AND version=?",
                           (product,variant,version),"事实版本不存在")[0]
        usage = "production" if purpose in ("production", "outbound") else "research"
        asset = sku.allow(db, key, usage, account, whole=typ == "asset" and key not in scoped)
        sku.verify_source_bytes(db, asset, checked)
        if item.get("assetDigest", asset["digest"]) != asset["digest"]:
            raise HTTPException(409, "素材原件摘要已变化，请重新组装")
        if item.get("accessVersion") and item["accessVersion"] != asset_knowledge.access_version(db, asset):
            raise HTTPException(409, "素材或其来源的授权、事实或版本已变化")
        if typ == "asset":
            if asset["version"] != version:
                raise HTTPException(409,"素材修订已变更")
            return sku.row(db,"SELECT summary FROM parse WHERE digest=? ORDER BY rowid LIMIT 1",
                           (asset["digest"],),"缺少素材解析")[0]
        if typ != "fragment":
            raise HTTPException(422,"未知的上下文来源")
        for fragment in sku.fragments(db, key, usage, account):
            if fragment["version"] == version:
                if any(k in item and item[k] != fragment.get(k)
                       for k in ("region", "seconds", "method", "confidence")):
                    raise HTTPException(409, "标注位置或方法已变化，请核对原片段")
                item.update({k: fragment[k] for k in ("region", "seconds", "method", "confidence")
                             if k in fragment})
                return fragment["text"]
        raise HTTPException(403, "片段已撤回、替代或所属素材已纠正")

    def view(self, db, manifest, target=None, materialize=True):
        purpose = target or manifest["purpose"]
        inputs, gaps = [], json.loads(manifest["gaps"])
        saved = db.execute("SELECT metadata FROM node_selection WHERE manifest=?", (manifest["id"],)).fetchone()
        selection = json.loads(saved[0]) if saved else {}
        stale = selection.get("bindingGeneration", 0) != node_memory.generation(db, manifest["account"])
        styles = []
        examples = []
        newly_invalid = False
        refs = json.loads(manifest["refs"])
        scoped = {r["key"] for r in refs if r["kind"] == "fragment"}
        checked = set()
        for pin in selection.get("similarAssets", ()):
            if stale:
                continue  # Each input is rejected by its existing generation check below.
            try:
                marker = {key: pin[key] for key in ("method","mode","usage","sourceFragment","digest")}
                asset_retrieval.confirm(db, manifest["account"], selection["bindingGeneration"],
                                        manifest["asset"], pin["assetId"], pin["fragment"], marker)
            except HTTPException as exc:
                gaps.append(dict(kind="comparison", key=pin["assetId"], field="相近素材", reason=exc.detail))
                newly_invalid = True
            except (KeyError, TypeError, ValueError):
                gaps.append(dict(kind="comparison", key=pin.get("assetId","") if isinstance(pin,dict) else "",
                                 field="相近素材", reason="原检索依据不完整，请重新比较"))
                newly_invalid = True
        for ref in refs:
            try:
                if stale:
                    raise HTTPException(409, "账号绑定代次变化，请按当前授权新建清单")
                value = self.read(db, ref, manifest["account"], purpose, checked=checked, scoped=scoped)
                if ref.get("digest") and sha256(value.encode()).hexdigest() != ref["digest"]:
                    raise HTTPException(409, "输入摘要已变化，请重新组装")
            except HTTPException as exc:
                gaps.append({**ref, "reason":exc.detail})
                newly_invalid = True
                continue
            if ref["kind"] == "style":
                if purpose != "outbound" and materialize:
                    styles.append(ref["styleReference"])
                    if ref["styleReference"]["step"] == "example":
                        examples.append(value)
                continue
            inputs.append({**ref, **({"value":value} if materialize else {})})
        if purpose == "outbound":
            refs = [r for r in refs if r["kind"] != "style"]
            gaps = [{k: v for k, v in gap.items() if k != "styleReference"} for gap in gaps]
        lines = [f'{line["field"]}：{line["value"]}' for line in inputs] if materialize else []
        return {
            "selection":selection, "commandId":manifest["command"],
            "manifestId":manifest["id"],"accountId":manifest["account"],"workId":manifest["work"],
            "branch":manifest["branch"],"purpose":purpose,"packageVersion":manifest["package"],
            "state":"历史" if manifest["finished"] else "待复核" if newly_invalid else "在制",
            "inputs":inputs, **({"styleReferences": styles} if styles else {}), "references":refs, "gaps":gaps,
            # A consumer can render or submit only a complete delivery input. No external request occurs here.
            "outboundChecks":[{"receipt":r["id"],"checked":r["checked"],"gaps":json.loads(r["gaps"])} for r in db.execute("SELECT * FROM node_egress_check WHERE manifest=? ORDER BY rowid",(manifest["id"],))],
            "ready":not gaps, "document":"\n".join(lines + examples) if materialize and not gaps else "",
        }

    def execute(self, account, command: NodeInput):
        # Initializes v0 if needed. The selected version is fixed for this command and for session recovery.
        self.check_column(account, command.flowId)
        package = self.packages.pin(account,command.packageVersion)
        data = command.model_dump(mode="json",exclude={"commandId"})
        for field in ("flowId", "query", "memoryBudget", "bindingGeneration"):
            if data[field] == NodeInput.model_fields[field].default:
                data.pop(field)
        if not command.supportingAssets:
            data.pop("supportingAssets")  # Preserve signatures of prior single-asset commands.
        for extra in data.get("supportingAssets", ()):
            if extra.get("comparison") is None:
                extra.pop("comparison", None)  # Keep manual selection retries byte-compatible.
        signature = sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        asset_id = str(command.assetId)
        with self.db() as db:
            old = db.execute("SELECT * FROM node_manifest WHERE command=?", (str(command.commandId),)).fetchone()
            if old:
                if old["account"] != account or old["signature"] != signature:
                    raise HTTPException(409,"命令已用于其他节点输入")
                return self.view(db,old)
            if command.bindingGeneration not in (None, node_memory.generation(db, account)):
                raise HTTPException(409, "账号绑定已变化，请重新选择账号")
            sku.permitted(db,asset_id,account)
            asset = sku.current(db,asset_id)
            version = package["version"]
            candidates = [self.ref("package",account,version,k,account) for k in NODE_FIELDS[command.purpose] if package["fields"].get(k)]
            if command.purpose != "outbound":
                candidates += [self.ref("brand",r["fact"],1,"共享品牌事实",r["owner"]) for r in db.execute(
                    "SELECT g.fact,f.owner FROM directory.package_fact_grant g JOIN directory.package_fact f ON g.fact=f.id WHERE g.account=? ORDER BY f.rowid",(account,))]
            if command.purpose not in ("routing", "research"):
                candidates += [
                    {**self.ref("style", ref["assetId"], ref["assetVersion"], style_references.LABELS[ref["step"]], account),
                     "styleReference": ref}
                    for ref in package["styleReferences"]
                ]
            candidates += [{**self.ref("fact",json.dumps([asset["sku"],asset["variant"]],ensure_ascii=False),
                                   sku.latest(db,asset["sku"],asset["variant"]),"SKU 事实","共享"),"sourceAsset":asset_id},
                           self.ref("asset",asset_id,asset["version"],"素材解析","共享")]
            candidates += [self.ref("fragment",asset_id,n,"标注片段","共享") for n in dict.fromkeys(command.fragments)]
            seen = {asset_id}
            related = []
            for extra in command.supportingAssets:
                key = str(extra.assetId)
                if key in seen:
                    raise HTTPException(422, "同一素材不能在本清单重复登记")
                seen.add(key)
                sku.permitted(db, key, account)
                supporting = sku.current(db, key)
                if extra.comparison:
                    expected = "production" if command.purpose in ("production", "outbound") else "research"
                    if extra.comparison.usage != expected or len(extra.fragments) > 1 or command.bindingGeneration is None:
                        raise HTTPException(409, "使用目的或比较片段已变化，请按当前节点重新选择")
                    related.append(asset_retrieval.confirm(
                        db, account, command.bindingGeneration, asset_id, key,
                        extra.fragments[0] if extra.fragments else None, extra.comparison.model_dump(),
                    ))
                candidates.append(self.ref("asset", key, supporting["version"], "补充素材解析", "共享"))
                candidates.extend(self.ref("fragment", key, n, "补充素材片段", "共享")
                                  for n in dict.fromkeys(extra.fragments))
            # Explicit fragment choices always win. Search the selected primary
            # material only, never add assets, supporting clips or outbound fields.
            terms = asset_search.words(command.query)
            retrieval = {"similarAssets": related} if related else {}
            if command.flowId:
                retrieval["flowId"] = command.flowId
            if terms and not command.fragments and command.purpose != "outbound":
                usage = "production" if command.purpose == "production" else "research"
                try:
                    found = asset_search.lookup(db, asset, account, node_memory.generation(db, account), terms, usage)
                except HTTPException:
                    pass  # The explicit material read records the blocking gap.
                else:
                    selected = found["fragments"][:5]
                    candidates.extend(self.ref("fragment", asset_id, item["version"], "标注片段", "共享")
                                      for item in selected)
                    retrieval["assetSearch"] = {
                        "method": found["method"], "source": found["source"],
                        "assetId": asset_id, "assetVersion": found["assetVersion"],
                        "accessVersion": found["accessVersion"], "usage": usage,
                        "fragments": [item["version"] for item in selected],
                        "omitted": len(found["fragments"]) - len(selected),
                    }
            return self.save(db, account, command.workId, command.branch, command.purpose, asset_id,
                             version, str(command.commandId), signature, candidates, command.query, command.memoryBudget, **retrieval)

    def save(self, db, account, work, branch, purpose, asset_id, version, command, signature,
             candidates, query, budget, pinned=None, **stage):
        gen = node_memory.generation(db, account)
        memories, omitted = node_memory.select(db, account, purpose, work, branch, query, budget, gen, pinned, stage.get("flowId", ""))
        usage = "production" if purpose in ("production", "outbound") else "research"
        assets = [r["key"] for r in candidates if r["kind"] == "asset"]
        selected = {(r["key"], r["version"]) for r in candidates if r["kind"] == "fragment"}
        for key in assets:
            if purpose == "outbound":
                continue
            try:
                ratings = asset_knowledge.assessments(db, key, account, gen)
            except HTTPException:
                continue  # The explicit asset below will report its own blocking gap.
            for rating in ratings:
                ref = {**self.ref("assessment", key, rating["revision"], "本号用途评价", account),
                       "assessmentId": rating["commandId"], "fragment": rating["fragment"]}
                if rating["usage"] != usage or (rating["fragment"] and (key, rating["fragment"]) not in selected):
                    omitted.append({**ref, "reason": "评价用途或片段不匹配"})
                else:
                    candidates.append(ref)
        reads, denied = [], []
        checked = set()
        scoped = {key for key, _ in selected}
        for ref in candidates + memories:
            try:
                value = self.read(db, ref, account, purpose, checked=checked, scoped=scoped)
                if ref["kind"] in {"asset", "fragment"}:
                    asset = sku.current(db, ref["key"])
                    ref["assetDigest"] = asset["digest"]
                    ref["accessVersion"] = asset_knowledge.access_version(db, asset)
            except HTTPException as exc:
                denied.append({**ref, "reason": exc.detail})
            else:
                reads.append({**ref, "digest": sha256(value.encode()).hexdigest()})
        manifest = str(uuid4())
        db.execute("INSERT INTO node_manifest VALUES(?,?,?,?,?,?,?,?,?,?,?,0)",
            (manifest,account,work,branch,purpose,asset_id,version,command,signature,json.dumps(reads),json.dumps(denied)))
        metadata = dict(bindingGeneration=gen, accessCheckAt=time.time(), memoryBudget=budget,
                        inheritedQuery=pinned is not None,
                        queryDigest=sha256(query.encode()).hexdigest() if query else "",
                        rankingPolicy="事实和偏好优先 · 具体偏好优先 · 关键词命中 · 工作范围 v2",
                        omitted=omitted, **{"causedBy": "explicit", **stage})
        db.execute("INSERT INTO node_selection VALUES(?,?)", (manifest, json.dumps(metadata)))
        return self.view(db,db.execute("SELECT * FROM node_manifest WHERE id=?",(manifest,)).fetchone())

    def stage(self, account, manifest_id, run_id, step_id, plan_revision, purpose, query="", caused_by="plan_change"):
        """Bind a planning step to the run baseline and resolve live references inside one transaction."""
        if purpose not in NODE_FIELDS:
            raise HTTPException(422, "未知计划阶段")
        identity = [account, str(run_id), str(step_id), plan_revision]
        command = "stage-" + asset_knowledge.digest(identity)
        signature = asset_knowledge.digest([manifest_id, purpose, query, caused_by])
        with self.db() as db:
            source = sku.row(db, "SELECT * FROM node_manifest WHERE id=? AND account=?",
                             (manifest_id, account), "当前账号无此基线")
            current = self.view(db, source, "outbound" if purpose == "outbound" else None)
            if source["finished"] or not current["ready"]:
                raise HTTPException(409, "原清单已归档或依据失效，请复核后再继续")
            previous = db.execute("SELECT * FROM node_manifest WHERE command=?", (command,)).fetchone()
            if previous:
                if previous["signature"] != signature:
                    raise HTTPException(409, "计划步骤的输入已变化，请提交新修订")
                return self.view(db, previous)
            package = json.loads(sku.row(db, "SELECT body FROM directory.package_version WHERE account=? AND version=?",
                                         (account, source["package"]), "固定账号包不存在")[0])
            candidates = [self.ref("package", account, source["package"], k, account)
                          for k in NODE_FIELDS[purpose] if package.get(k)]
            # Keep private pins for later permission checks even when the public view omits them.
            candidates.extend(ref for ref in json.loads(source["refs"])
                              if ref["kind"] not in {"package", "memory", "assessment"}
                              and not (purpose in ("routing", "research") and ref["kind"] == "style"))
            if purpose not in ("routing", "research") and source["purpose"] in ("routing", "research"):
                for ref in self.packages.style_references(db, account, source["package"]):
                    if ref["step"] == "example":
                        candidates.append({
                            **self.ref("style", ref["assetId"], ref["assetVersion"], style_references.LABELS["example"], account),
                            "styleReference": ref,
                        })
            pinned = None
            if (current["selection"].get("queryDigest") or current["selection"].get("inheritedQuery")) and not query:
                pinned = {ref["key"] for ref in current["references"] if ref["kind"] == "memory"}
            related = current["selection"].get("similarAssets")
            return self.save(db, account, source["work"], source["branch"], purpose, source["asset"],
                             source["package"], command, signature, candidates, query,
                             current["selection"].get("memoryBudget", 12), parentManifest=manifest_id, pinned=pinned,
                             runId=run_id, stepId=step_id, planRevision=plan_revision, causedBy=caused_by,
                             **({"flowId":current["selection"]["flowId"]} if current["selection"].get("flowId") else {}),
                             **({"similarAssets":related} if related else {}))

    def recover(self, account, manifest_id, outbound=False):
        with self.db() as db:
            result = sku.row(db,"SELECT * FROM node_manifest WHERE id=? AND account=?",(manifest_id,account),"当前账号无该节点")
            return self.view(db,result,"outbound" if outbound else None)


def routes(accounts, active):
    store = NodeContext(accounts)
    router = APIRouter(prefix="/{account_id}/node-context")
    def owner(account_id, request):
        if active(request) != str(account_id):
            raise HTTPException(403,"节点不属于当前经营账号")
        return str(account_id)

    @router.get("")
    def list_nodes(account_id: UUID, request: Request, response: Response):
        account=owner(account_id,request)
        response.headers["Cache-Control"]="no-store"
        with store.db() as db:
            rows=db.execute("SELECT * FROM node_manifest WHERE account=? ORDER BY rowid DESC",(account,)).fetchall()
            return [store.view(db,r,materialize=False) for r in rows]

    @router.post("")
    def run_node(account_id: UUID, command: NodeInput, request: Request):
        return store.execute(owner(account_id,request),command)

    @router.get("/requests/{command_id}")
    def node_receipt(account_id: UUID, command_id: UUID, bindingGeneration: int,
                     request: Request, response: Response):
        """Only inspect a prior local command. A lookup never creates a manifest or dispatches work."""
        from .operating_accounts_api import selected_scope
        from .read_ledger import ledger

        account = owner(account_id, request)
        expected = (account, bindingGeneration)
        if selected_scope(store.root, request) != expected:
            raise HTTPException(409, "账号或绑定代次已变化，请重新打开节点记录")
        response.headers["Cache-Control"] = "private, no-store"
        with ledger(store.root / "sku-library.sqlite3", "node_manifest") as db:
            record = db and db.execute("SELECT id FROM node_manifest WHERE command=? AND account=?",
                                       (str(command_id), account)).fetchone()
        result = store.recover(account, record["id"]) if record else None
        if selected_scope(store.root, request) != expected or result and (
            result["commandId"] != str(command_id) or result["selection"].get("bindingGeneration", 0) != bindingGeneration
        ):
            raise HTTPException(409, "原操作归属或版本已改变，请重新核对")
        return result

    @router.post("/memories")
    def memory(account_id: UUID, data: MemoryInput, request: Request):
        account=owner(account_id,request)
        if not data.start.tzinfo or not data.end.tzinfo or data.end<=data.start:
            raise HTTPException(422,"请填写有效的反例记忆起止时间及其时区")
        with store.db() as db:
            if not data.text.strip():
                raise HTTPException(422, "请输入反例内容")
            store.check_column(account, data.flowId)
            return node_memory.change(db, account, node_memory.Proposal(
                flowId=data.flowId,
                commandId=data.commandId or uuid4(), bindingGeneration=data.bindingGeneration if data.bindingGeneration is not None else node_memory.generation(db, account),
                subject="限时反例", kind="counterexample", source="本号人工登记", evidence="人工确认",
                text=data.text, start=data.start, end=data.end), immediate=True)

    @router.get("/memories")
    def memories(account_id: UUID, request: Request, response: Response):
        account = owner(account_id, request)
        response.headers["Cache-Control"] = "no-store"
        with store.db() as db:
            return node_memory.listing(db, account)

    @router.get("/columns")
    def columns(account_id: UUID, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return store.columns(owner(account_id, request))

    @router.post("/memories/proposals")
    def propose(account_id: UUID, data: node_memory.Proposal, request: Request):
        account = owner(account_id, request)
        with store.db() as db:
            store.check_column(account, data.flowId)
            return node_memory.change(db, account, data)

    @router.post("/memories/{memory_id}")
    def decide(account_id: UUID, memory_id: UUID, data: node_memory.Decision, request: Request):
        account = owner(account_id, request)
        with store.db() as db:
            return node_memory.change(db, account, data, str(memory_id))

    def fragment(db, account, manifest_id, index, generation):
        source = sku.row(db, "SELECT * FROM node_manifest WHERE account=? AND id=?",
                         (account, str(manifest_id)), "当前账号无此清单")
        row = store.view(db, source, materialize=False)
        if generation != row["selection"].get("bindingGeneration", 0) or generation != node_memory.generation(db, account):
            raise HTTPException(409, "账号绑定已变化")
        refs = [ref for ref in row["references"] if ref["kind"] == "fragment"]
        if not 1 <= index <= len(refs):
            raise HTTPException(404, "原清单没有此片段")
        ref = refs[index - 1]
        # A sibling fragment may be withdrawn. Never reuse the merged document in this case.
        if ref not in row["inputs"] or any(g["kind"] != "fragment" for g in row["gaps"]):
            raise HTTPException(409, "片段或依赖依据已失效，请返回原清单复核")
        value = store.read(db, ref, account, "research")
        if sha256(value.encode()).hexdigest() != ref.get("digest"):
            raise HTTPException(409, "片段内容已变化")
        return row, ref

    @router.get("/{manifest_id}/fragments/{index}")
    def check_fragment(account_id: UUID, manifest_id: UUID, index: int, bindingGeneration: int,
                       request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with store.db() as db:
            row, ref = fragment(db, owner(account_id, request), manifest_id, index, bindingGeneration)
            return {"version": ref["version"], "branch": row["branch"]}

    @router.post("/{manifest_id}/fragments/{index}")
    def use_fragment(account_id: UUID, manifest_id: UUID, index: int, data: FragmentUse, request: Request):
        account = owner(account_id, request)
        with store.db() as db:
            row, ref = fragment(db, account, manifest_id, index, data.bindingGeneration)
            signature = asset_knowledge.digest([account, str(manifest_id), index, data.bindingGeneration])
            command = "fragment-" + signature  # Reopening the same citation must not duplicate a selection.
            old = db.execute("SELECT * FROM node_manifest WHERE command=?", (command,)).fetchone()
            if old:
                if old["signature"] != signature:
                    raise HTTPException(409, "操作编号已用于另一份清单")
                return store.view(db, old)
            asset = next((r for r in row["inputs"] if r["kind"] == "asset" and r["key"] == ref["key"]), None)
            if not asset:
                raise HTTPException(409, "缺少片段的原素材")
            package = json.loads(sku.row(db, "SELECT body FROM directory.package_version WHERE account=? AND version=?",
                                         (account, row["packageVersion"]), "固定账号包不存在")[0])
            fields = [store.ref("package", account, row["packageVersion"], field, account)
                      for field in NODE_FIELDS["research"] if package.get(field)]
            return store.save(db, account, row["workId"], row["branch"], "research", ref["key"],
                              row["packageVersion"], command, signature, [*fields, asset, ref], "", 0,
                              parentManifest=str(manifest_id), causedBy="chat_fragment",
                              flowId=row["selection"].get("flowId", ""))

    @router.get("/{manifest_id}")
    def recover(account_id: UUID,manifest_id: UUID,request: Request,response: Response,outbound:bool=False):
        response.headers["Cache-Control"]="no-store"
        return store.recover(owner(account_id,request),str(manifest_id),outbound)

    @router.post("/{manifest_id}/outbound-check")
    def outbound_check(account_id: UUID, manifest_id: UUID, request: Request):
        account=owner(account_id,request)
        with store.db() as db:
            saved=sku.row(db,"SELECT * FROM node_manifest WHERE account=? AND id=?",(account,str(manifest_id)),"当前账号无该节点")
            result=store.view(db,saved,"outbound")
            receipt=str(uuid4())
            db.execute("INSERT INTO node_egress_check VALUES(?,?,?,?)",(receipt,str(manifest_id),time.time(),json.dumps(result["gaps"])))
            return {**result,"receipt":receipt}

    @router.post("/{manifest_id}/finish")
    def finish(account_id: UUID,manifest_id: UUID,request: Request):
        account=owner(account_id,request)
        with store.db() as db:
            row=sku.row(db,"SELECT * FROM node_manifest WHERE account=? AND id=?",(account,str(manifest_id)),"该节点不存在")
            if not store.view(db,row)["ready"]:
                raise HTTPException(409,"请处置缺口后再归档")
            db.execute("UPDATE node_manifest SET finished=1 WHERE id=?",(str(manifest_id),))
            return {"finished":True}
    return router
