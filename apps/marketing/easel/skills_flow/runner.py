"""Replay deterministic control paths and reuse each committed action receipt."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import RLock
import time

from fastapi import HTTPException

from . import draft_requirements, grants
from .graph import Plan, bounded, digest, require, SECRET_VALUE
from .plugins import platform
from .service import load, save, uid, verify_version


class Pause(Exception):
    pass


def reason(error):
    if isinstance(error, HTTPException):
        message = error.detail
    elif isinstance(error, ValueError) and type(error).__name__ != "ValidationError":
        message = str(error)
    else:
        message = "节点执行异常，请核查原操作和本地配置，按原任务重试"
    if not isinstance(message, str) or SECRET_VALUE.search(message):
        return "节点数据无效，请检查配置和敏感信息"
    return message[:512]


class Runner:
    def __init__(self, service, account, run):
        self.service = service
        self.key = account
        self.run = run
        self.start = time.monotonic() - run["elapsed"]
        self.graph = run["snapshot"]["graph"]
        self.mutex = RLock()
        self.last = {s["path"]: s for s in run["steps"]}

        self.skipped = set(run.get("skippedPaths", []))
        self.reusable = {}
        if info := run.get("rehearsal"):
            with service.db() as db:
                prior = load(db, account, "run", info["runId"])
            self.reusable = {
                step["path"]: step for step in prior["steps"]
                if step["status"] == "completed" and step["path"] in info["reusable"]
            }

    def checkpoint(self):
        with self.mutex, self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = load(db, self.key, "run", self.run["id"])
            if current["status"] == "cancelled":
                self.run.update(status="cancelled", waitId="", error=current["error"])
            self.run["elapsed"] = time.monotonic() - self.start
            save(db, self.key, "run", self.run)
        if self.run["status"] == "cancelled":
            raise Pause()

    def guard(self):
        require(self.service.account(self.key) == self.run["bindingGeneration"], "账号已变更，请重新核对", 403)
        require(
            time.monotonic() - self.start < self.graph.get("timeoutSeconds", 60),
            "执行超时，请核对结果并调整预算后新建任务",
            409,
        )
        with self.service.db() as db:
            if self.run.get("grantId"):
                grant = self.run["grantId"]
                grants.verify(self.service, db, grant, grants.read(grant))
            if load(db, self.key, "run", self.run["id"])["status"] == "cancelled":
                raise Pause()

    def drive(self):
        try:
            self.guard()
            if self.run.get("reviewing"):
                self.editorial_revision()
                raise Pause()
            output = self.frame(self.run["snapshot"], self.run["inputs"], "")
            self.guard()
            self.run.update(output=output, status="completed")
        except Pause:
            pass
        except Exception as exc:
            if self.run.get("reviewing"):
                self.run["steps"][-1].update(status="failed",error=reason(exc),endedAt=time.time())
            self.run.update(status="failed", error=reason(exc))
        try:
            self.checkpoint()
        except Pause:
            pass
        return self.run

    def editorial_revision(self):
        from ..editorial_flow_revision import resolve
        step=self.run["steps"][-1]
        require(step["actionId"]==self.run["reviewing"],"修订操作与原记录不符",409)
        snapshot=self.run["snapshot"]
        ctx=self.context(snapshot,snapshot["nodes"][step["nodeId"]],step)
        inputs=resolve(ctx,step)
        self.guard()
        step.update(status="waiting",waitId=uid(),inputs=inputs,error="",endedAt=time.time())
        self.run.update(status="waiting",waitId=step["waitId"],error="")
        self.run.pop("reviewing")

    def frame(self, snapshot, inputs, prefix):
        plan = Plan(snapshot["graph"])
        return self.group(plan, snapshot, inputs, prefix, "", {}, {})

    def group(self, plan, snapshot, inputs, prefix, scope, outputs, ports):
        """A branch contributes only if its selected port reaches the next layer."""
        results = {}
        for layer in plan.layers[scope]:
            ready = []
            for i in layer:
                node = plan.nodes[i]
                upstream = [src for src, port in plan.inbound[i] if src in outputs and ports[src] == port]
                if not upstream and i != plan.start:
                    if prefix + i not in self.skipped:
                        self.skipped.add(prefix + i)
                        self.run.setdefault("skippedPaths", []).append(prefix + i)
                    continue
                data = deepcopy(inputs) if i == plan.start else {}
                for src in upstream:
                    data.update(outputs[src])
                for key, path in node.get("mapping", {}).items():
                    src, field = path.split(".")
                    record = inputs if src == "input" else outputs.get(src, {})
                    require(field in record, f"{i} 缺少映射字段 {path}，请检查上游输出")
                    data[key] = record[field]
                ready.append((i, data))

            def execute(pair):
                node_id, data = pair
                if node_id in plan.loops:
                    return self.loop(plan, snapshot, inputs, prefix, node_id, data, outputs, ports)
                return self.node(snapshot, node_id, data, prefix + node_id)

            # Concurrent pure branches, serialized decisions and business writes.
            parallel = [
                pair
                for pair in ready
                if snapshot["nodes"][pair[0]]["effect"] == "read"
                and plan.nodes[pair[0]]["kind"] not in ("human", "subflow", "loop")
            ]
            if len(parallel) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(parallel))) as pool:
                    futures = {i: pool.submit(execute, (i, data)) for i, data in parallel}
                for i, future in futures.items():
                    outputs[i], ports[i] = future.result()
            else:
                parallel = []
            for i, data in ready:
                if i not in outputs:
                    outputs[i], ports[i] = execute((i, data))
                if not plan.outbound[i] or scope and (scope, ports[i]) in plan.outbound[i]:
                    results.update(outputs[i])
        return results

    def loop(self, plan, snapshot, inputs, prefix, i, data, outputs, ports):
        config = snapshot["nodes"][i]["config"]
        for index in range(config["limit"] + 1):
            path = f"{prefix}{i}[{index}]"
            output, port = self.node(snapshot, i, data, path, iteration=index)
            if port == "exit":
                return output, port
            data = self.group(plan, snapshot, inputs, path + "/", i, {**outputs, i: output}, {**ports, i: port})
        raise ValueError("循环执行超出预算")

    def begin(self, snapshot, i, path, data):
        with self.mutex:
            previous = self.last.get(path)
            if previous and previous["status"] == "completed":
                return previous
            if previous and previous["status"] == "running":
                # A subflow stays open while its child waits or resumes. Only
                # the interrupted leaf needs a new attempt and step budget.
                if snapshot["nodes"][i]["kind"] == "subflow":
                    return previous
                previous.update(status="interrupted", error="执行中断，按原业务编号查回")
            require(
                len(self.run["steps"]) < self.graph.get("maxSteps", 256),
                "达到执行步数上限，请调整预算后新建任务",
                409,
            )
            pin = snapshot["nodes"][i]
            step = {
                "nodeId": i,
                "path": path,
                "actionId": digest([self.run["id"], path]),
                "attempt": previous["attempt"] + 1 if previous else 1,
                "status": "running",
                "inputs": data,
                "output": {},
                "error": "",
                "startedAt": time.time(),
                "flowId": snapshot["flowId"],
                "version": snapshot["version"],
                "effect": pin["effect"],
                "cost": 0 if self.run["trial"] else pin["cost"],
            }
            self.run["steps"].append(step)
            self.last[path] = step
            self.checkpoint()
            return step

    def context(self, snapshot, pin, step):
        with self.service.db() as db:
            selected = self.service.datasets(db, self.key, snapshot["datasets"])
        for k, obj in selected.items():
            require(digest(obj["data"]) == snapshot["datasets"][k], "数据集已变化，请重新选择", 403)
        ctx = {
            "app": self.service.app,
            "accountId": self.key,
            "bindingGeneration": self.run["bindingGeneration"],
            "flowId": snapshot["flowId"],
            "version": snapshot["version"],
            "runId": self.run["id"],
            "actionId": step["actionId"],
            "trial": self.run["trial"],
            "source": self.run["source"],
            "datasets": {k: d["data"] for k, d in selected.items()},
            "frozen": deepcopy(pin["frozen"]),
            "guard": self.guard,
            "policy": deepcopy(self.run.get("policies", {}).get(snapshot["digest"], {})),
        }
        if pin["kind"].startswith("editorial."):
            ctx.update(nodeId=step["nodeId"], flowDigest=snapshot["digest"])
            if pin["kind"] == "editorial.collect" and "editorialAdmissions" in self.run:
                ctx["admissionDigest"] = self.run["editorialAdmissions"].get(snapshot["digest"], {}).get(step["nodeId"])
        if "manuscript.create" in pin["permissions"] and not self.run["trial"]:
            if pin["kind"] == "editorial.deliver" and pin["effect"] == "write":
                ctx["editorial_writer"] = self.service.drafts
            ctx["draftContractDigest"] = self.run.get("draftContractDigest")
            ctx["flowDigest"] = self.run["snapshot"]["digest"]

        # The plugin may change its own context, never the action identity or preview mode.
        draft_scope = {
            name: ctx.get(name)
            for name in (
                "accountId", "bindingGeneration", "actionId", "runId", "flowId",
                "flowDigest", "version", "trial", "guard", "draftContractDigest",
            )
        }
        draft_scope["policy"] = deepcopy(ctx["policy"])

        def create(data, config):
            self.guard()
            require(
                pin["effect"] == "write" and "manuscript.create" in pin["permissions"],
                "插件缺少稿件写入权限",
                403,
            )
            platform(config)
            return draft_requirements.create(self.service.drafts(), draft_scope, data, config)

        ctx["draft"] = create
        return ctx

    def node(self, snapshot, i, data, path, iteration=None):
        self.guard()
        bounded(data)
        step = self.begin(snapshot, i, path, data)
        if step["status"] == "completed":
            return step["output"], step["port"]
        pin = snapshot["nodes"][i]
        kind = pin["kind"]
        config = deepcopy(pin["config"])
        plugin = self.service.plugins.get(kind)
        try:
            verify_version(plugin, pin, i, resuming=True)
            ctx = self.context(snapshot, pin, step)
            if plugin.authorize:
                require(plugin.authorize(ctx, config) is not False, "插件权限不足，请核对账号授权", 403)
            port = ""
            if kind == "human":
                step.update(status="waiting", waitId=uid(), message=config["message"], port="")
                self.run.update(status="waiting", waitId=step["waitId"])
                self.checkpoint()
                raise Pause()
            prior = self.reusable.get(path)
            if prior and digest(prior["inputs"]) == digest(data):
                output, port = prior["output"], prior["port"]
                step["reusedActionId"] = prior["actionId"]
            elif kind == "subflow":
                output = self.frame(pin["subflow"], data, path + "/")
            else:
                self.guard()
                fn = plugin.preview if self.run["trial"] and plugin.preview else plugin.run
                output = fn(ctx, deepcopy(data), config)
                if kind == "condition":
                    field = config["field"]
                    require(field in data, "缺少分支判断字段 " + field)
                    port = "true" if digest(data[field]) == digest(config["equals"]) else "false"
                if kind == "loop":
                    port = (
                        "exit"
                        if iteration >= config["limit"] or data.get(config["untilField"]) is True
                        else "body"
                    )
            require(isinstance(output, dict), "节点输出须为对象")
            bounded(output)
            with self.mutex:
                step.update(status="completed", output=output, port=port, endedAt=time.time())
                self.checkpoint()
            return output, port
        except Pause:
            raise
        except Exception as exc:
            with self.mutex:
                step.update(status="failed", error=reason(exc), endedAt=time.time())
                self.checkpoint()
            raise
