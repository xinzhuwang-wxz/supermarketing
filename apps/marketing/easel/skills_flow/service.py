"""Account-local flow versions, immutable run inputs and idempotent commands."""

from contextlib import closing, contextmanager, ExitStack
from copy import deepcopy
from importlib import import_module
import json
import re
import sqlite3
import time
from uuid import uuid4

from fastapi import HTTPException

from ..file_lock import FileLock
from ..manuscripts import Conflict
from ..recovery_fence import running_writer
from .graph import Invalid, Plan, bounded, digest, encode, ensure, ident, positive, require, shape
from .plugins import installed, registry
from . import clip, draft_requirements, grants


def uid():
    return uuid4().hex


def load(db, account, kind, key):
    require(ident(key), "对象编号无效")
    row = db.execute(
        "SELECT body FROM objects WHERE account=? AND kind=? AND id=?", (account, kind, key)
    ).fetchone()
    require(row, "对象不存在或当前账号无权访问", 404)
    return json.loads(row[0])


def save(db, account, kind, obj):
    db.execute(
        "INSERT INTO objects VALUES(?,?,?,?,?) ON CONFLICT(account,kind,id) DO UPDATE SET "
        "body=excluded.body,updated=excluded.updated",
        (account, kind, obj["id"], encode(obj), time.time()),
    )


def version_of(flow, version):
    require(positive(version, len(flow["versions"])), "请先启用流程或选择现有版本", 409)
    return flow["versions"][version - 1]


def dataset_meta(obj):
    return {k: obj[k] for k in ("id", "flowId", "name", "status", "digest")}


def checked_name(value):
    require(isinstance(value, str) and value.strip() and len(value) <= 120, "请输入 1–120 字名称")
    return value.strip()


LOCAL_PERMISSIONS = {
    "manuscript.create",
    "dataset.read",
    "editorial.read",
    "editorial.prepare",
    "rsi.read",
    "rsi.propose",
    "asset.research",
    "asset.production",
    "asset.derive",
}


def verify_version(plugin, pin, node, *, resuming=False):
    ensure(set(pin["permissions"]) <= LOCAL_PERMISSIONS, node, "插件请求了未由平台授权的能力")
    required = f"插件 {pin['kind']} v{pin['version']}"
    if pin["kind"] == "skill":
        required += f" 和本机技能 {pin['frozen']['skillId']} v{pin['frozen']['version']}"
    ensure(
        plugin and plugin.version == pin["version"]
        and digest(plugin.pinned_declaration(pin["config"])) == pin["declaration"],
        node,
        f"请恢复{required}，或重新启用流程并新建运行",
    )
    freeze = plugin.freeze
    if resuming and pin["kind"] == "editorial.collect":
        freeze = getattr(plugin, "resume_freeze", freeze)
    try:
        frozen = freeze(deepcopy(pin["config"])) if freeze else {}
    except ValueError as error:
        if pin["kind"] in ("editorial.collect", clip.KIND):
            raise Invalid(node, str(error)) from None
        raise
    ensure(
        digest(frozen) == digest(pin["frozen"]), node, "技能、模型或评价标准版本变化，请恢复原版本或重新启用"
    )


class FlowService:
    def __init__(self, app, plugins=None, scope=None, session="", *, draft_writer=None):
        self._draft_writer = draft_writer
        self.app = app
        self.accounts = app.OPERATING_ACCOUNTS
        self.root = self.accounts.root
        self.plugins = registry(installed() if plugins is None else plugins)
        self.scope = scope
        self.session = session
        self.delegation = None

    def drafts(self):
        if self._draft_writer is None:
            factory = getattr(self.app, "manuscript_drafts", None)
            if factory is None:
                from ..manuscript_policy import writer
                outputs = getattr(self.app, "OUTPUTS_DIR", None)
                require(outputs is not None, "当前执行环境未指定稿库目录", 503)
                self._draft_writer = writer(self.accounts, outputs)
            else:
                require(callable(factory), "当前执行环境未接入稿库写入服务", 503)
                self._draft_writer = factory(self.app)
        return self._draft_writer

    @contextmanager
    def db(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.root / "skills-flow.sqlite3", timeout=10)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS objects (account TEXT, kind TEXT, id TEXT, body TEXT, "
                "updated REAL, PRIMARY KEY(account,kind,id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS commands (account TEXT, request TEXT, hash TEXT, "
                "result TEXT, PRIMARY KEY(account,request))"
            )
            yield db

    def account(self, key):
        require(isinstance(key, str), "账号标识无效")
        if self.scope:
            require(key == self.scope(), "经营账号已切换，请刷新后重试", 403)
        if not key:
            return None
        account = self.accounts.get(key)
        generation = account["bindingGeneration"]
        if account["bound"]:
            require(
                "identity" in self.accounts.binding_status(key, generation)["actions"],
                "账号已撤权，请核对授权后再试",
                403,
            )
        return generation

    def catalog(self, accountId):
        generation = self.account(accountId)
        result = {"accountId": accountId, "plugins": [p.declaration() for p in self.plugins.values()]}
        if not accountId:
            for plugin in result["plugins"]:
                for skill in plugin.get("skills", []):
                    if "asset.production" in skill["permissions"]:
                        skill.update(available=False, reason="请先选择经营账号并授权制作素材")
        with running_writer(self.root), self.db() as db:
            if clip.KIND in self.plugins:
                current = clip.state(db, accountId)
                result["clip"] = dict(current, declaration=self.plugins[clip.KIND].declaration())
                if not current["active"] or current["generation"] != generation:
                    result["plugins"] = [p for p in result["plugins"] if p["kind"] != clip.KIND]
            for kind in ("flow", "run", "dataset"):
                rows = db.execute(
                    "SELECT body FROM objects WHERE account=? AND kind=? ORDER BY updated DESC",
                    (accountId, kind),
                )
                objects = [json.loads(r[0]) for r in rows]
                if kind == "dataset":
                    objects = [dataset_meta(d) for d in objects if d["status"] == "active"]
                if kind == "flow":
                    objects = [dict(f, grantId=f.get("grantId", "")) for f in objects]
                result[kind + "s"] = objects
        return result

    def datasets(self, db, key, ids):
        result = {}
        for i in ids:
            obj = load(db, key, "dataset", i)
            require(obj["status"] == "active", "数据集已撤权或删除，请移除引用后重新启用", 403)
            result[i] = obj
        return result

    def freeze(self, db, key, flow_id, graph, version):
        plan = Plan(graph)
        snapshots = {}
        datasets = self.datasets(db, key, graph.get("datasets", []))
        for i, n in plan.nodes.items():
            kind = n["kind"]
            p = self.plugins.get(kind)
            ensure(p, i, "缺少节点插件，请安装对应版本")
            ensure(set(p.permissions) <= LOCAL_PERMISSIONS, i, "插件请求了未由平台授权的能力")
            config = {**p.defaults, **n.get("config", {})}
            ensure(config.keys() == p.defaults.keys(), i, "请移除未声明的配置字段")
            # Check newly authored mappings without changing how an existing snapshot resumes.
            if kind in {"copy.text", "manuscript.draft"}:
                for field, path in n.get("mapping", {}).items():
                    src, output = path.split(".")
                    if (field in {"title", "body"} and output == "characterCount"
                            and src != "input" and plan.nodes[src]["kind"] == "copy.text"):
                        raise Invalid(i, f"{path} 是数字，{field} 需要文本，请改用 title 或 body")
            if kind == "loop":
                ensure(
                    positive(config["limit"], 32) and isinstance(config["untilField"], str),
                    i,
                    "循环上限须为 1–32 次",
                )
            if kind == "condition":
                ensure(isinstance(config["field"], str) and config["field"], i, "请选择条件字段")
            if kind == "human":
                ensure(
                    isinstance(config["message"], str) and config["message"].strip(), i, "请填写人工确认说明"
                )
            if kind == "dataset":
                ensure(
                    ident(config["datasetId"]) and config["datasetId"] in datasets, i, "请显式选择获准的数据集"
                )
            if kind == "copy.text":
                ensure(all(isinstance(v, str) for v in config.values()), i, "标题和正文请填写文本")
            try:
                if p.validate:
                    p.validate(deepcopy(config))
                projected = p.pin_config(config) if hasattr(p, "pin_config") else None
                frozen = p.freeze(deepcopy(config)) if p.freeze else {}
                bounded(frozen)
                ensure(isinstance(frozen, dict), i, "插件未返回版本信息")
            except (ValueError, OSError) as exc:
                raise Invalid(
                    i, str(exc) if isinstance(exc, ValueError) else "技能文件不可用，请检查安装"
                ) from None
            pin = {
                "kind": kind,
                "version": p.version,
                "config": config,
                "frozen": frozen,
                "declaration": digest(p.pinned_declaration(config)),
                "permissions": p.permissions,
                "effect": p.effect,
                "cost": 0,
            }
            if kind == clip.KIND:
                pin["installation"] = clip.check(db, key, self.account(key))["installation"]
            if kind == "editorial.collect" and projected is not None:
                pin["editorialRequirements"] = projected
            if kind == "skill":
                ensure({"permissions", "effect", "cost"} <= frozen.keys(), i, "技能缺少权限和费用声明")
                ensure(key or "asset.production" not in frozen["permissions"], i, "请先选择经营账号")
                ensure(set(frozen["permissions"]) <= set(p.permissions), i, "技能超出插件权限")
                ensure(frozen["cost"] == 0 and frozen["effect"] in ("read", "write"), i, "仅允许本机免费技能")
                ensure(frozen["effect"] != "write" or p.preview is not None, i, "缺少技能试运行能力")
                pin.update({k: frozen[k] for k in ("permissions", "effect", "cost")})
            if kind == "subflow":
                fid = config["flowId"]
                ensure(
                    ident(fid) and fid != flow_id and type(config["version"]) is int,
                    i,
                    "请指定其他已启用的子流程",
                )
                child = load(db, key, "flow", fid)
                sub = version_of(child, config["version"] or child["activeVersion"])
                self.verify(db, key, sub, (flow_id,))
                pin["subflow"] = sub
            snapshots[i] = pin
        if any(pin["frozen"].get("billing") == "provider" for pin in snapshots.values()):
            for pin in snapshots.values():
                if pin["kind"] in {"editorial.pitch", "editorial.write", "editorial.review"}:
                    pin["cost"] = None
        result = {
            "graph": graph,
            "nodes": snapshots,
            "flowId": flow_id,
            "version": version,
            "datasets": {k: v["digest"] for k, v in datasets.items()},
        }
        bounded(result, 2_097_152)
        return dict(result, digest=digest(result))

    def verify(self, db, key, snapshot, stack=(), *, resuming=False):
        require(snapshot["flowId"] not in stack and len(stack) < 5, "子流程递归或嵌套超过五层")
        require(
            digest({k: v for k, v in snapshot.items() if k != "digest"}) == snapshot["digest"],
            "流程版本校验失败，请恢复原始快照",
            409,
        )
        for k, obj in self.datasets(db, key, snapshot["datasets"]).items():
            require(snapshot["datasets"][k] == digest(obj["data"]), "数据集版本变化，请重新选择", 409)
        for i, pin in snapshot["nodes"].items():
            if pin["kind"] == clip.KIND:
                clip.check(db, key, self.account(key), pin)
            verify_version(self.plugins.get(pin["kind"]), pin, i, resuming=resuming)
            if "subflow" in pin:
                self.verify(db, key, pin["subflow"], stack + (snapshot["flowId"],), resuming=resuming)

    def delegated(self, grant, proof, body):
        record = grants.authorize(self, grant, proof)
        require(isinstance(body, dict) and set(body) == {"requestId", "inputs"}, "仅允许提交请求编号和运行输入")
        with self.db() as db:
            flow = grants.verify(self, db, grant, record)
        self.delegation = (grant, record)
        try:
            return self.execute(
                record["accountId"],
                dict(body, action="run", flowId=flow["id"], revision=flow["revision"]),
                source="agent",
            )
        finally:
            self.delegation = None

    def policies(self, db, key, generation, snapshot):
        try:
            rsi_flow = import_module("easel.rsi_flow")
        except ModuleNotFoundError as exc:
            if exc.name != "easel.rsi_flow":
                raise
            return {}
        if not hasattr(rsi_flow, "freeze_policy"):
            return {}
        result = {}

        def collect(item):
            if item["digest"] in result:
                return
            if hasattr(rsi_flow, "freeze_in_transaction"):
                policy = rsi_flow.freeze_in_transaction(db, key, generation, item["flowId"], item["version"])
            else:
                policy = rsi_flow.freeze_policy(self.app, key, item["flowId"], item["version"])
            require(isinstance(policy, dict), "生效策略无效，请核对批准版本")
            result[item["digest"]] = policy
            for pin in item["nodes"].values():
                if "subflow" in pin:
                    collect(pin["subflow"])

        collect(snapshot)
        bounded(result)
        return result

    def execute(self, accountId, body, source="ui"):
        from .runner import Runner

        require(isinstance(body, dict), "请提交操作对象")
        bounded(body)
        body = deepcopy(body)
        action = body.get("action")
        request_id = body.get("requestId", uid() if action == "validate" else None)
        require(
            isinstance(request_id, str) and re.fullmatch(r"[\w.:-]{1,160}", request_id), "请提供稳定的请求编号"
        )
        require(source in ("ui", "agent", "schedule") and isinstance(action, str), "请求来源或操作无效")
        require(source == "ui" or action in ("run", "retry", "resume", "cancel"), "此操作须由人执行", 403)
        if source == "agent":
            require(self.delegation and action == "run", grants.DENIED, 403)
            fingerprint = digest(
                [source, self.delegation[0], {k: v for k, v in body.items() if k != "revision"}]
            )
        else:
            fingerprint = digest([source, body])
        generation = self.account(accountId)
        with running_writer(self.root), ExitStack() as locks:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if self.delegation:
                    grants.verify(self, db, *self.delegation)
                previous = db.execute(
                    "SELECT hash,result FROM commands WHERE account=? AND request=?", (accountId, request_id)
                ).fetchone()
                if previous:
                    require(previous[0] == fingerprint, "该请求编号已用于不同参数，请查回原请求", 409)
                    result = json.loads(previous[1])
                    if "runId" in result:
                        return {"run": load(db, accountId, "run", result["runId"])}
                    return result
                try:
                    result = self.command(db, accountId, body, source, generation, locks)
                except Invalid as exc:
                    if action == "validate":
                        return {"issues": [{"nodeId": exc.node, "message": str(exc)}]}
                    raise HTTPException(409, str(exc)) from None
                except Conflict as exc:
                    raise HTTPException(409, str(exc)) from exc
                except (ValueError, OSError):
                    raise HTTPException(409, "插件版本暂不可用，请恢复安装后重试") from None
                except HTTPException as exc:
                    if action == "validate":
                        return {"issues": [{"nodeId": "", "message": exc.detail}]}
                    raise
                if action == "validate":
                    return result
                receipt = {"runId": result["run"]["id"]} if "run" in result else result
                db.execute(
                    "INSERT INTO commands VALUES(?,?,?,?)",
                    (accountId, request_id, fingerprint, encode(receipt)),
                )
            if "run" in result and action != "cancel":
                return {"run": Runner(self, accountId, result["run"]).drive()}
            return result

    def command(self, db, key, body, source, generation, locks):
        action = body["action"]
        fid = body.get("flowId")
        fields = {
            "registerClip": "contract expected generation",
            "uninstallClip": "expected generation",
            "trialClip": "inputs expected generation",
            "validate": "graph flowId",
            "delegate": "flowId revision",
            "withdraw": "flowId revision",
            "save": "name graph flowId revision",
            "layout": "flowId revision positions",
            "activate": "flowId revision",
            "rollback": "flowId revision version",
            "copy": "flowId revision name",
            "dataset": "flowId name data",
            "revoke": "flowId datasetId",
            "deleteDataset": "flowId datasetId",
            "run": "flowId revision inputs",
            "trial": "flowId revision inputs fromRunId fromNodeId",
            "confirm": "runId waitId editorialReviews approvedOnly",
            "reviseEditorial": "runId waitId baseDigest title paragraphs confirmed summary visualReview chart images titleRefs refs",
            "returnEditorial": "runId waitId baseDigest reason",
            "retry": "runId",
            "cancel": "runId",
            "resume": "runId",
        }
        require(
            action in fields and not body.keys() - {"requestId", "action"} - set(fields[action].split()),
            "操作或参数无效",
        )
        if action in ("registerClip", "uninstallClip", "trialClip"):
            require(clip.KIND in self.plugins, "当前未安装本机片段检查", 409)
            return clip.command(self, db, key, body, generation, locks)
        if action == "validate":
            self.freeze(db, key, fid or "", body.get("graph"), 0)
            return {"issues": []}
        if action in ("confirm", "retry", "resume", "cancel","reviseEditorial","returnEditorial"):
            run = load(db, key, "run", body.get("runId"))
            require(source == "ui" or source == run["source"], "请从原入口接续该任务", 403)
            require(run["bindingGeneration"] == generation, "账号绑定已变化，请核对后新建运行", 403)
            # A retry or cancellation can replace the failed status before any new round reads it.
            if run["status"] == "failed" and any(run.get("policies", {}).values()):
                run["failedBeforeRecovery"] = True
            if action == "cancel":
                require(run["status"] in ("running", "waiting", "failed"), "操作已结束", 409)
                run.update(status="cancelled", waitId="", error="已取消，已完成的本地操作保留")
            else:
                required = {"retry":"failed","resume":"running"}.get(action,"waiting")
                require(run["status"] == required, "运行状态已变化，请刷新", 409)
                self.lock(locks, run["id"])
                if run.get("grantId"):
                    grants.verify(self, db, run["grantId"], grants.read(run["grantId"]))
                from ..editorial_flow_requirements import verify_run

                self.verify(db, key, run["snapshot"], resuming=True)
                verify_run(self.app, run)
                if required == "waiting":
                    require(
                        run["waitId"] and run["waitId"] == body.get("waitId"), "人工确认已失效，请刷新", 409
                    )
                    step = next(s for s in run["steps"] if s.get("waitId") == run["waitId"])
                    if action == "confirm":
                        from ..editorial_flow_revision import validate_confirmation
                        validate_confirmation(
                            self, run, step, body.get("editorialReviews"), body.get("approvedOnly")
                        )
                        step.update(status="completed", output=step["inputs"], confirmedAt=time.time())
                    else:
                        from ..editorial_flow_revision import prepare
                        prepare(self,run,step,body)
                run.update(status="running", error="", waitId="")
            save(db, key, "run", run)
            return {"run": run}
        if action == "save" and not fid:
            flow = {"id": uid(), "revision": 0, "activeVersion": 0, "versions": []}
        else:
            flow = load(db, key, "flow", fid)
        if action in ("dataset", "revoke", "deleteDataset"):
            if action == "dataset":
                require(isinstance(body.get("data"), dict), "请提供共享数据对象")
                ds = {
                    "id": uid(),
                    "name": checked_name(body.get("name")),
                    "flowId": fid,
                    "data": body["data"],
                    "digest": digest(body["data"]),
                    "status": "active",
                }
            else:
                ds = load(db, key, "dataset", body.get("datasetId"))
                require(ds["flowId"] == fid, "请从数据集所属流程操作", 403)
                ds["status"] = "deleted" if action == "deleteDataset" else "revoked"
                if action == "deleteDataset":
                    ds.pop("data", None)
            save(db, key, "dataset", ds)
            return {"dataset": dataset_meta(ds)}
        if flow["revision"]:
            require(
                type(body.get("revision")) is int and flow["revision"] == body["revision"],
                "流程已更新，请刷新后核对",
                409,
            )
        if action in ("delegate", "withdraw"):
            if action == "delegate":
                require(not key or self.session, "请通过当前经营账号委托", 403)
                snapshot = version_of(flow, flow["activeVersion"])
                self.verify(db, key, snapshot)
                flow["grantId"] = grants.issue(self, key, generation, snapshot)
            else:
                flow["grantId"] = ""
            save(db, key, "flow", flow)
            return {"grantId": flow["grantId"]}
        if action in ("activate", "rollback"):
            flow["grantId"] = ""
        if action == "save":
            shape(body.get("graph"))
            flow.update(name=checked_name(body.get("name")), draft=body["graph"])
        elif action == "layout":
            # Only the current draft owns mutable positions; snapshots and grants stay pinned.
            positions = body.get("positions")
            draft = deepcopy(flow["draft"])
            ids = {node["id"] for node in draft["nodes"]}
            require(isinstance(positions, dict) and positions and set(positions) <= ids,
                    "请提供当前草稿中已有节点的位置")
            for node in draft["nodes"]:
                if node["id"] in positions:
                    node["position"] = positions[node["id"]]
            shape(draft)
            flow["draft"] = draft
        elif action == "activate":
            version = len(flow["versions"]) + 1
            snapshot = self.freeze(db, key, fid, flow["draft"], version)
            flow["versions"].append(snapshot)
            flow["activeVersion"] = version
        elif action == "rollback":
            snapshot = version_of(flow, body.get("version"))
            self.verify(db, key, snapshot)
            flow.update(activeVersion=snapshot["version"], draft=snapshot["graph"])
        elif action == "copy":
            draft = flow["draft"]
            draft["datasets"] = []
            for n in draft["nodes"]:
                if n["kind"] in ("dataset", "subflow"):
                    n["config"] = {}
            flow = {
                "id": uid(),
                "name": checked_name(body.get("name", flow["name"] + " 副本")),
                "draft": draft,
                "activeVersion": 0,
                "revision": 0,
                "versions": [],
            }
        elif action in ("run", "trial"):
            inputs = body.get("inputs", {})
            require(isinstance(inputs, dict), "运行输入须为对象")
            trial = action == "trial"
            snapshot = (
                self.freeze(db, key, fid, flow["draft"], 0)
                if trial
                else version_of(flow, flow["activeVersion"])
            )
            self.verify(db, key, snapshot)
            run = {
                "id": uid(),
                "flowId": fid,
                "accountId": key,
                "version": snapshot["version"],
                "requestId": body["requestId"],
                "source": source,
                "trial": trial,
                "status": "running",
                "waitId": "",
                "error": "",
                "inputs": inputs,
                "inputDigest": digest(inputs),
                "policies": self.policies(db, key, generation, snapshot),
                "grantId": self.delegation[0] if self.delegation else "",
                "output": {},
                "snapshot": snapshot,
                "steps": [],
                "bindingGeneration": generation,
                "createdAt": time.time(),
                "elapsed": 0,
            }
            from ..editorial_flow_requirements import admit

            if "fromRunId" in body or "fromNodeId" in body:
                from .rehearsal import prepare

                require("inputs" not in body, "修改主输入请另开试运行")
                previous = load(db, key, "run", body.get("fromRunId"))
                prepare(previous, run, body.get("fromNodeId"))
            draft_requirements.pin(self.drafts, db, run)
            admit(self.app, run)
            self.lock(locks, run["id"])
            save(db, key, "run", run)
            return {"run": run}
        flow.setdefault("grantId", "")
        flow["revision"] += 1
        save(db, key, "flow", flow)
        return {"flow": flow}

    def lock(self, locks, run_id):
        lock = FileLock(self.root / "flow-locks" / (run_id + ".lock"))
        require(lock.acquire(False), "该任务正在执行，请刷新查询进度", 409)
        locks.callback(lock.close)
