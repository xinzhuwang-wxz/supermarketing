"""Account-scoped run ledger over the original work, material pins and reservation."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from PIL import Image
from .account_packages import AccountPackages
from . import sku_library, work_generation, work_run_plan as plan, work_runs_control as control
from . import work_run_queue as scheduler, work_composition
from .harnesses.dsh_model_config import receipt_route
from .generation_contract import contract_summary
from .candidate_routing import can_use
from .package_releases import report as release_history
from .method_canvas import read_compilation
from .node_context import NodeContext
from .work_allocation import allocation_ledger
from .recovery_fence import require_dispatch, running_writer


def fail(message):
    raise HTTPException(409, message)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def uid():
    return str(uuid4())


def stamp():
    return datetime.now(timezone.utc).isoformat()


def one(db, query, args, message):
    found = db.execute(query, args).fetchone()
    if not found:
        raise HTTPException(404, message)
    return found


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS work_run(
    id TEXT PRIMARY KEY,work TEXT REFERENCES allocation_work(id),account TEXT, reservation TEXT,
    compile TEXT,manifest TEXT,branch TEXT,package INTEGER,method INTEGER,asset TEXT,asset_version INTEGER,
    revision INTEGER,budget INTEGER,state TEXT,created TEXT, UNIQUE(work,compile,manifest,branch))""",
    """CREATE TABLE IF NOT EXISTS work_run_node(
    run TEXT REFERENCES work_run(id),key TEXT,label TEXT,kind TEXT,dependencies TEXT,state TEXT,generation INTEGER,
    attempt TEXT,artifact TEXT,actor TEXT,minutes INTEGER,changes TEXT,PRIMARY KEY(run,key))""",
    """CREATE TABLE IF NOT EXISTS work_run_plan(
    run TEXT REFERENCES work_run(id),revision INTEGER,previous INTEGER,evidence TEXT,added TEXT,affected TEXT,
    budget INTEGER,created TEXT, PRIMARY KEY(run,revision))""",
    """CREATE TABLE IF NOT EXISTS work_run_attempt(
    id TEXT PRIMARY KEY, run TEXT REFERENCES work_run(id),node TEXT,generation INTEGER,actor TEXT,
    lease_until REAL,state TEXT,request TEXT UNIQUE,mode TEXT,fault TEXT,created TEXT,
    UNIQUE(run,node,generation))""",
    """CREATE TABLE IF NOT EXISTS work_run_request(
    id TEXT PRIMARY KEY,attempt TEXT UNIQUE REFERENCES work_run_attempt(id),state TEXT,fee_status TEXT,
    fee_cents INTEGER,session TEXT,call TEXT,process_ended INTEGER,detail TEXT)""",
    """CREATE TABLE IF NOT EXISTS work_run_fee_entry(
    request TEXT PRIMARY KEY REFERENCES work_run_request(id),bill_line TEXT UNIQUE NOT NULL,
    cents INTEGER NOT NULL,actor TEXT NOT NULL,evidence TEXT NOT NULL,recorded TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS work_run_fee_limit(
    request TEXT PRIMARY KEY REFERENCES work_run_request(id),model TEXT NOT NULL,ceiling INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS work_run_event(id INTEGER PRIMARY KEY,run TEXT REFERENCES work_run(id),
    node TEXT,attempt TEXT,kind TEXT,detail TEXT,created TEXT)""",
    """CREATE INDEX IF NOT EXISTS work_event_attempt_kind ON work_run_event(attempt,kind)""",
    """CREATE INDEX IF NOT EXISTS work_event_run_kind ON work_run_event(run,kind,id)""",
    """CREATE TABLE IF NOT EXISTS work_run_command(id TEXT PRIMARY KEY, work TEXT,run TEXT REFERENCES work_run(id),
    account TEXT,signature TEXT)""",
    """CREATE TABLE IF NOT EXISTS work_run_release(
    run TEXT PRIMARY KEY REFERENCES work_run(id),release TEXT NOT NULL,reserved INTEGER NOT NULL,
    selection TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS work_run_release_id ON work_run_release(release)""",
    """CREATE TABLE IF NOT EXISTS work_run_artifact(id TEXT PRIMARY KEY,run TEXT REFERENCES work_run(id),node TEXT,
    attempt TEXT,name TEXT,mime TEXT,digest TEXT,content BLOB NOT NULL)""",
    *work_generation.SCHEMA,
    *scheduler.SCHEMA,
]


class WorkRuns:
    def __init__(self, directory):
        self.directory = directory
        self.manifests = NodeContext(directory)

    @contextmanager
    def db(self):
        with allocation_ledger(self.directory) as db:
            for sql in SCHEMA:
                db.execute(sql)
            yield db

    @staticmethod
    def owner(db, account, work):
        record = one(
            db, "SELECT * FROM allocation_work WHERE id=?", (work,), "找不到原工作"
        )
        if record["account"] != account:
            raise HTTPException(403, "工作不属于当前经营账号")
        return record

    @staticmethod
    def run(db, account, work, rid):
        return one(
            db,
            "SELECT * FROM work_run WHERE id=? AND work=? AND account=?",
            (rid, work, account),
            "无法在此工作找到原 Run",
        )

    @staticmethod
    def window_blockers(record, reservation):
        reasons = []
        now = datetime.now(timezone.utc)
        if record["state"] != "ready":
            reasons.append("原工作尚未获准执行，请复核分配")
        if datetime.fromisoformat(record["deadline"]) <= now:
            reasons.append("原工作已过截止，请重新分配")
        if reservation is None:
            reasons.append("原工作缺少有效资源预留")
        else:
            day = date.fromisoformat(reservation["day"])
            today = now.astimezone(ZoneInfo("Asia/Shanghai")).date()
            if day != today:
                when = "尚未开始" if day > today else "已结束"
                reasons.append(f"当前时间不在原工作的北京时间资源窗口内，{day.isoformat()} 的预留{when}")
        return reasons

    def candidate_scope(self, db, account, work, *, pinned=None):
        record = self.owner(db, account, work)
        reservation = db.execute("SELECT * FROM allocation_reservation WHERE work=? AND account=?",
                                 (work, account)).fetchone()
        # Scoped reevaluations may have carried this work without evaluating its account anew.
        decisions = db.execute(
            """SELECT d.detail,m.decision,r.inputs FROM allocation_decision d
            JOIN allocation a ON a.id=d.allocation JOIN match_run r ON r.id=a.run
            JOIN match_result m ON m.run=r.id AND m.account=d.account
            WHERE d.work=? AND d.account=? ORDER BY a.version DESC""",
            (work, account),
        )
        chosen = None
        for row in decisions:
            decision = json.loads(row["detail"])
            if decision.get("carried_from"):
                continue
            chosen = (decision, json.loads(row["decision"]), json.loads(row["inputs"]))
            break
        if not chosen:
            fail("请先按本号重新匹配主素材并完成分配")
        decision, match, inputs = chosen
        actual = AccountPackages(self.directory).generation_context(account)
        generation = actual["binding_generation"]
        if match.get("bindingGeneration", 0) != generation or decision.get("bindingGeneration", generation) != generation:
            fail("账号绑定代次已变化，请按当前授权重新匹配和分配")
        active = actual["package"]["version"]
        if not pinned and match["package_version"] != active:
            fail(f"当前账号包为 v{active}，分配仍使用 v{match['package_version']}，请先重新匹配并调整分配")
        materials = match.get("asset_refs")
        if materials is None:
            materials = [asset for asset in inputs["assets"] if can_use(asset, account)]
        reasons = self.window_blockers(record, reservation)
        if (decision["state"] != "ready" or not reservation or decision["reservation"] != reservation["id"]):
            reasons.append("当前工作没有匹配原预留的可执行分配决定")
        brief = db.execute("SELECT c.brief_version FROM campaign c JOIN work_ref w ON w.campaign=c.id WHERE w.id=?",
                           (work,)).fetchone()
        if not brief or decision.get("brief_version", 1) != brief[0]:
            reasons.append("活动简报已变化，请先按最新简报重新匹配并调整分配")
        return reservation, match["package_version"], generation, materials, reasons

    def candidate_inputs(self, account, work, compilation_id, manifest_id, branch, version, materials):
        result = read_compilation(self.directory, account, compilation_id)
        if result["compileId"] != compilation_id:
            fail("编译编号与原记录不符，请重新试编译")
        context = self.manifests.recover(account, manifest_id)
        selected = result["selectionManifest"]
        if (
            context.get("selection", {}).get("parentManifest")
            or not context["ready"]
            or context["state"] == "历史"
            or context["workId"] != work
            or context["branch"] != branch
            or context["purpose"] not in {"production", "outbound"}
            or context["packageVersion"] != result["packageVersion"]
        ):
            fail("上下文归属、分支、用途、固定包版或权限与原工作不符")
        if any(
            ref.get("digest")
            and sha256(ref["value"].encode()).hexdigest() != ref["digest"]
            for ref in context["inputs"]
        ):
            fail("具名上下文字段的正文摘要已变更，原清单不可重用")
        primary = next((ref for ref in context["references"] if ref["kind"] == "asset"), None)
        if not primary or primary["key"] != selected["assetId"] or primary["version"] != selected["assetVersion"]:
            fail("上下文未固定同一素材及版本")
        if result["packageVersion"] != version:
            fail(f"所选编译和清单为账号包 v{result['packageVersion']}，请在本工作按当前账号包 v{version} 重新准备")
        if not any(a["id"] == selected["assetId"] and a["version"] == selected["assetVersion"]
                   and a.get("whole", True) for a in materials):
            fail("主素材或版本不属于本号候选，请重新匹配并选择本次分配中的主图")
        return result, context

    def admission(self, db, account, work, compilation_id, manifest_id, branch, pinned=None):
        reservation, version, _, materials, reasons = self.candidate_scope(db, account, work, pinned=pinned)
        if reasons:
            fail(reasons[0])
        if pinned:
            if pinned["reservation"] != reservation["id"] or pinned["budget"] > reservation["cents"]:
                fail("原预留或预算已变更，需要重新准入")
            version = pinned["package"]
        result, context = self.candidate_inputs(account, work, compilation_id, manifest_id, branch, version, materials)
        return reservation, result, context

    def admitted(self, db, run):
        brief = plan.changes(db, run)
        if brief and brief["blocking"]:
            fail("活动要求已变更，请以新基线开启后续运行")
        work_generation.require_binding(self.directory, work_generation.snapshot(db, run))
        return self.admission(
            db,
            run["account"],
            run["work"],
            run["compile"],
            plan.effective_manifest(db, run),
            run["branch"],
            run,
        )

    @staticmethod
    def event(db, rid, node, attempt, kind, detail):
        db.execute(
            "INSERT INTO work_run_event(run,node,attempt,kind,detail,created) VALUES(?,?,?,?,?,?)",
            (rid, node, attempt, kind, encode(detail), stamp()),
        )

    @staticmethod
    def command_seen(db, account, work, rid, data):
        previous = db.execute(
            "SELECT * FROM work_run_command WHERE id=?", (data["commandId"],)
        ).fetchone()
        signature = sha256(encode(data).encode()).hexdigest()
        if previous:
            if (
                previous["account"] != account
                or previous["work"] != work
                or (rid and previous["run"] != rid)
                or previous["signature"] != signature
            ):
                fail("命令已用于其他工作或载荷")
            return previous["run"], signature
        return None, signature

    @staticmethod
    def save_command(db, account, work, run, key, signature):
        db.execute(
            "INSERT INTO work_run_command VALUES(?,?,?,?,?)",
            (key, work, run, account, signature),
        )

    @staticmethod
    def add_node(db, rid, key, label, kind, deps):
        db.execute(
            "INSERT INTO work_run_node VALUES(?,?,?,?,?,'pending',0,NULL,NULL,NULL,0,'')",
            (rid, key, label, kind, encode(deps)),
        )

    @staticmethod
    def release_pin(db, rid):
        record = db.execute("SELECT selection FROM work_run_release WHERE run=?", (rid,)).fetchone()
        return json.loads(record[0]) if record else None

    def reserve_release(self, db, account, rid, manifest, budget):
        packages = AccountPackages(self.directory)
        with packages.db() as catalog:
            releases = release_history(catalog, account)
            if not any(r["candidateVersion"] is not None for r in releases):
                return
            head = packages.head(catalog, account)
            if manifest["packageVersion"] != head["active"]:
                fail("新 Run 须使用当前生效账号包，请重新匹配并固定输入")
            release = next((r for r in releases if r["candidateVersion"] == head["active"]), None)
            if release is None:
                return
            if release["state"] != "active":
                fail("限域试用已暂停新采用，请核查依据或回退")
            reserved = db.execute(
                "SELECT COALESCE(SUM(reserved),0) FROM work_run_release WHERE release=?",
                (release["releaseId"],),
            ).fetchone()[0]
            if reserved >= release["budgetFen"] or reserved + budget > release["budgetFen"]:
                fail("限域试用预算不足，暂停新采用")
            target = release["target"]
            reference = next((item for item in manifest["inputs"]
                              if item["kind"] == "package" and item["field"] == target["field"]
                              and item["value"] == target["candidateValue"]), None)
            if reference is None:
                fail("节点清单未消费裁决中的试用字段，请重新固定输入")
            selection = {
                "releaseId": release["releaseId"], "decisionId": release["decisionId"],
                "packageVersion": head["active"], "field": target["field"],
                "fieldSha256": reference["digest"], "reservedFen": budget,
            }
            db.execute("INSERT INTO work_run_release VALUES(?,?,?,?)",
                       (rid, release["releaseId"], budget, encode(selection)))
            self.event(db, rid, None, None, "release_pinned", selection)

    def baseline_comparison(self, db, previous, compiled, context):
        rid = previous["id"]
        candidate = plan.compilation_evidence(self.directory, previous["account"], compiled)
        original = None
        try:
            before = self.manifests.recover(previous["account"], plan.effective_manifest(db, previous))
            work_generation.require_binding(self.directory, work_generation.snapshot(db, previous))
            old = read_compilation(self.directory, previous["account"], previous["compile"])
            if (old["compileId"] == previous["compile"] and old["packageVersion"] == previous["package"]
                    and old["definitionVersion"] == previous["method"]
                    and old["selectionManifest"]["assetId"] == previous["asset"]
                    and old["selectionManifest"]["assetVersion"] == previous["asset_version"]):
                original = plan.compilation_evidence(self.directory, previous["account"], old)
        except (HTTPException, OSError, ValueError, KeyError):
            before = None
        delta = plan.baseline_delta(self.directory, previous, original, candidate)
        options = plan.reuse_options(db, previous, compiled, before, context, self.release_pin(db, rid), delta)
        for option in options:
            if not option["eligible"]:
                continue
            try:
                self.verify_reuse(db, previous, {option["node"]: plan.graph(db, rid)[option["node"]]})
            except HTTPException:
                option.update(eligible=False, reason="原件摘要或步骤权限未通过检查")
        creative = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='creative_version'").fetchone():
            from .creative_versions import CreativeStore

            version = db.execute("""SELECT id,number FROM creative_version WHERE run=? AND account=? AND work=?
                                    ORDER BY number DESC LIMIT 1""", (rid, previous["account"], previous["work"])).fetchone()
            if version:
                reviews, approved = CreativeStore.approval(db, version["id"])
                creative = {**dict(version), "approved": bool(approved), "reviewCount": len(reviews)}
        comparison = {
            "creative": creative, "dependencies": delta,
            "previousRun": rid, "revision": previous["revision"], "epoch": plan.control(db, rid)["epoch"],
            "state": previous["state"], "brief": plan.changes(db, previous),
            "manifestId": context["manifestId"], "compileId": compiled["compileId"], "options": options,
            "outstanding": any(self.unresolved(db, rid, key) for key in plan.graph(db, rid)),
            "newPrimary": previous["asset"] != compiled["selectionManifest"]["assetId"]
                          or previous["asset_version"] != compiled["selectionManifest"]["assetVersion"],
            "newPackage": compiled["packageVersion"], "newMethod": compiled["definitionVersion"],
            "previousManifestId": plan.effective_manifest(db, previous),
        }
        return {**comparison, "digest": sha256(encode(comparison).encode()).hexdigest()}

    def baseline_inputs(self, account, work, rid):
        """List only live authorized images from the current account's matched candidate."""
        with self.db() as db:
            previous = self.run(db, account, work, rid)
            if db.execute("SELECT id FROM work_run WHERE work=? ORDER BY rowid DESC LIMIT 1", (work,)).fetchone()[0] != rid:
                fail("请从最近一次运行准备当前账号包")
            reservation, version, generation, materials, reasons = self.candidate_scope(db, account, work)
            images = []
            with sku_library.connect(self.directory.root) as assets:
                for ref in materials:
                    if not ref.get("whole", True):
                        continue
                    try:
                        asset = sku_library.allow(assets, ref["id"], "production", account=account)
                    except HTTPException as error:
                        if error.status_code not in (403, 404, 409):
                            raise
                        continue
                    if asset["version"] == ref["version"] and asset["mime"].startswith("image/"):
                        images.append({"id": asset["id"], "name": asset["name"], "version": asset["version"],
                                       "original": asset["id"] == previous["asset"]})
            return {"accountId": account, "workId": work, "runId": rid, "bindingGeneration": generation,
                    "packageVersion": version, "assets": images, "blockers": reasons,
                    "day": reservation["day"] if reservation else None}

    def preview_baseline(self, account, work, rid, compile_id, manifest_id, branch):
        with self.db() as db:
            previous = self.run(db, account, work, rid)
            if db.execute("SELECT id FROM work_run WHERE work=? ORDER BY rowid DESC LIMIT 1", (work,)).fetchone()[0] != rid:
                fail("请从最近一次运行选择新基线")
            reservation, version, _, materials, blockers = self.candidate_scope(db, account, work)
            compiled, context = self.candidate_inputs(account, work, compile_id, manifest_id, branch, version, materials)
            if db.execute("SELECT 1 FROM work_run WHERE work=? AND compile=? AND manifest=? AND branch=?",
                          (work, compile_id, manifest_id, branch)).fetchone():
                fail("该清单和编译已有执行记录，请另备一份上下文或选择新方法")
            comparison = self.baseline_comparison(db, previous, compiled, context)
            if previous["state"] not in {"paused", "completed", "superseded"}:
                blockers.append("原运行仍在进行，请先暂停新派发")
            if reservation:
                try:
                    plan.check_budget(db, previous, reservation["cents"], reservation["cents"])
                except HTTPException as error:
                    blockers.append(str(error.detail))
            names = {}
            with sku_library.connect(self.directory.root) as assets:
                for side in ("before", "after"):
                    evidence = comparison["dependencies"][side]
                    if evidence:
                        names[side] = sku_library.allow(assets, evidence["assetId"], "production", account)["name"]
            return {**comparison, "assetNames": names, "blockers": blockers, "day": reservation["day"] if reservation else None,
                    "canStart": not blockers and not comparison["outstanding"]}

    def carry_results(self, db, previous, current, comparison, chosen):
        eligible = {o["artifactId"]: o for o in comparison["options"] if o["eligible"]}
        if not set(chosen) <= eligible.keys() or len(set(chosen)) != len(chosen):
            fail("原件不在可沿用范围，请重新核对新旧基线")
        old = work_generation.snapshot(db, previous)
        new = work_generation.snapshot(db, current)
        if not old or not new or self.release_pin(db, current["id"]):
            fail("原交稿要求缺失或进入限域试用，请重新制作")
        for source_id in chosen:
            option = eligible[source_id]
            key, rid = option["node"], current["id"]
            if key == "body" and any(old.get(k) != v for k, v in new.items() if k not in {"digest", "workflow"}):
                fail("技能、偏好或正文要求发生变化，请重新制作正文")
            item = one(db, """SELECT * FROM work_run_artifact WHERE id=? AND run=? AND node=?""",
                       (source_id, previous["id"], key), "找不到原件")
            node = dict(db.execute("SELECT * FROM work_run_node WHERE run=? AND key=?", (rid, key)).fetchone())
            node["generation"] = 1
            artifact = self.save_artifact(db, rid, key, None, item["name"], item["mime"], item["content"])
            check = work_generation.check_node(db, current, node, artifact, item["name"], item["content"])
            if not check or check["blocked"]:
                fail("原件未满足新的交稿要求，请取消沿用并重新制作")
            db.execute("""UPDATE work_run_node SET generation=1,state='adopted',artifact=? WHERE run=? AND key=?""",
                       (artifact, rid, key))
            self.event(db, rid, key, None, "adopted", {
                "sourceRun": previous["id"], "sourceArtifact": source_id, "artifactId": artifact,
                "artifactSha256": item["digest"], "reason": option["reason"], "generation": 1})
        self.finalize(db, current["id"])

    def create(self, account, work, data):
        with self.db() as db:
            self.owner(db, account, work)
            old, signature = self.command_seen(db, account, work, None, data)
            if old:
                return self.view(db, self.run(db, account, work, old))
            existing = db.execute(
                "SELECT * FROM work_run WHERE work=? AND compile=? AND manifest=? AND branch=?",
                (work, data["compileId"], data["manifestId"], data["branch"]),
            ).fetchone()
            if existing:
                if data.get("continueFrom"):
                    fail("该编译和清单已有运行，请选择新基线或另备上下文")
                if data.get("budgetCents") is not None and data["budgetCents"] != existing["budget"]:
                    fail("请通过计划修订调整现有 Run 预算")
                rid = existing["id"]
            else:
                reservation, compiled, context = self.admission(
                    db, account, work, data["compileId"], data["manifestId"], data["branch"]
                )
                budget = reservation["cents"] if data.get("budgetCents") is None else data["budgetCents"]
                if budget > reservation["cents"]:
                    fail("Run 预算超出原工作预留")
                previous = db.execute(
                    "SELECT * FROM work_run WHERE work=? ORDER BY rowid DESC LIMIT 1", (work,)
                ).fetchone()
                rid = uid()
                comparison = None
                if data.get("continueFrom") and (not previous or previous["id"] != data["continueFrom"]):
                    fail("已有后续运行，请刷新后核对")
                if data.get("reuseArtifacts") and not (data.get("continueFrom") and data.get("expectedComparison")):
                    fail("请先核对新旧基线和要沿用的原件")
                if previous:
                    plan.check_budget(db, previous, budget, reservation["cents"])
                    if data.get("continueFrom") or previous["state"] != "completed":
                        if (previous["state"] not in {"paused", "completed", "superseded"} or data.get("continueFrom") != previous["id"]
                                or data.get("expectedEpoch") != plan.control(db, previous["id"])["epoch"]
                                or data.get("expectedRevision") != previous["revision"]
                                or not (data.get("reason") or "").strip()):
                            fail("请先暂停在制运行，并说明更换基线的原因")
                        comparison = self.baseline_comparison(db, previous, compiled, context)
                        if data.get("expectedComparison") and data["expectedComparison"] != comparison["digest"]:
                            fail("简报、原件或执行情况已变化，请重新核对新旧基线")
                        if comparison["outstanding"]:
                            fail("原运行仍有请求待核查，请先查回原请求")
                        if previous["state"] == "paused":
                            db.execute("UPDATE work_run SET state='superseded' WHERE id=?", (previous["id"],))
                        self.event(db, previous["id"], None, None, "superseded" if previous["state"] == "paused" else "continued", {
                            "successor": rid, "reason": data["reason"]})
                db.execute(
                    "INSERT INTO work_run VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rid,
                        work,
                        account,
                        reservation["id"],
                        compiled["compileId"],
                        context["manifestId"],
                        context["branch"],
                        compiled["packageVersion"],
                        compiled["definitionVersion"],
                        compiled["selectionManifest"]["assetId"],
                        compiled["selectionManifest"]["assetVersion"],
                        1,
                        budget,
                        "active",
                        stamp(),
                    ),
                )
                digest = work_generation.freeze(self.directory, db, account, work, rid, compiled, context)
                self.reserve_release(db, account, rid, context, budget)
                self.add_node(db, rid, "body", "正文", "copy", [])
                self.add_node(db, rid, "cover", "封面", "cover", [])
                db.execute(
                    "INSERT INTO work_run_plan VALUES(?,1,0,?,?,?,?,?)",
                    (
                        rid,
                        "原工作及固定编译、上下文准入",
                        encode(["body", "cover"]),
                        encode(["body", "cover"]),
                        budget,
                        stamp(),
                    ),
                )
                self.event(
                    db,
                    rid,
                    None,
                    None,
                    "admitted",
                    {
                        "composition": work_composition.pin(digest), "generationDigest": digest, "origin": plan.origin(db, work),
                        "comparison": comparison, "carried": data.get("reuseArtifacts") or [],
                        "brief": plan.baseline(db, work),
                        "previousRun": previous["id"] if previous else None,
                        "reason": data.get("reason", ""),
                        "revision": 1, "graph": plan.graph(db, rid),
                        "reservationId": reservation["id"],
                        "compileId": compiled["compileId"],
                        "manifestId": context["manifestId"],
                    },
                )
                if data.get("reuseArtifacts"):
                    self.carry_results(db, previous, self.run(db, account, work, rid), comparison, data["reuseArtifacts"])
            self.save_command(db, account, work, rid, data["commandId"], signature)
            return self.view(db, self.run(db, account, work, rid))

    def list(self, account, work):
        with self.db() as db:
            self.owner(db, account, work)
            return [
                self.view(db, r)
                for r in db.execute(
                    "SELECT * FROM work_run WHERE account=? AND work=? ORDER BY rowid DESC",
                    (account, work),
                )
            ]

    @staticmethod
    def artifact_info(db, artifact):
        if not artifact:
            return None
        x = one(
            db,
            "SELECT id,name,mime,digest,length(content) size FROM work_run_artifact WHERE id=?",
            (artifact,),
            "找不到产物",
        )
        return {
            "id": x["id"],
            "name": x["name"],
            "mime": x["mime"],
            "sha256": x["digest"],
            "size": x["size"],
        }

    def view(self, db, r):
        rid = r["id"]
        contract = work_generation.snapshot(db, r)
        reports = {}
        for record in db.execute("""SELECT a.node,a.id,c.report FROM work_run_artifact a
                JOIN work_generation_check c ON c.artifact=a.id WHERE a.run=? ORDER BY a.rowid DESC""", (rid,)):
            if record["node"] not in reports:
                reports[record["node"]] = {**json.loads(record["report"]), "artifactId": record["id"]}
        # A previous report is historical once a plan withdraws the artifact.
        for change in db.execute("SELECT detail FROM work_run_event WHERE run=? AND kind='plan_revised'", (rid,)):
            for old in json.loads(change[0]).get("invalidated", ()):
                if reports.get(old["node"], {}).get("artifactId") == old["artifact"]["id"]:
                    reports.pop(old["node"])
        nodes = [
            {
                "key": n["key"],
                "label": n["label"],
                "kind": n["kind"],
                "state": n["state"],
                "generation": n["generation"],
                "attemptId": n["attempt"],
                "artifact": self.artifact_info(db, n["artifact"]),
                "nodeCheck": reports.get(n["key"]),
                "actor": n["actor"],
                "minutes": n["minutes"],
                "changes": n["changes"],
                "dependsOn": json.loads(n["dependencies"]),
            }
            for n in db.execute(
                "SELECT * FROM work_run_node WHERE run=? ORDER BY rowid", (rid,)
            )
        ]
        plans = [
            {
                "revision": p["revision"],
                "previous": p["previous"],
                "evidence": p["evidence"],
                "added": json.loads(p["added"]),
                "affected": json.loads(p["affected"]),
                "budgetCents": p["budget"],
                "created": p["created"],
            }
            for p in db.execute(
                "SELECT * FROM work_run_plan WHERE run=? ORDER BY revision", (rid,)
            )
        ]
        attempts = []
        now = time.time()
        for a in db.execute(
            """SELECT a.*,n.attempt AS owner,n.state AS node_state,q.state AS delivery
               FROM work_run_attempt a LEFT JOIN work_run_node n ON n.run=a.run AND n.key=a.node
               LEFT JOIN work_run_request q ON q.attempt=a.id
               WHERE a.run=? ORDER BY a.rowid""", (rid,)
        ):
            state = a["state"]
            attached = a["id"] == a["owner"]
            if state == "claimed":
                # Older handoffs and retries detached unsent claims without closing them.
                # Never infer that a dispatched request was withdrawn.
                if a["delivery"]:
                    state = a["delivery"]
                elif not attached or a["node_state"] != "claimed":
                    state = "withdrawn_before_dispatch"
                elif a["lease_until"] <= now:
                    state = "expired"
            active = (attached and state in {"claimed", "running"}
                      and state == a["node_state"] and a["lease_until"] > now)
            attempts.append({
                "attemptId": a["id"], "node": a["node"], "generation": a["generation"],
                "actor": a["actor"], "state": state, "requestId": a["request"],
                "leaseUntil": a["lease_until"] if active else None,
                "lastLeaseUntil": a["lease_until"], "created": a["created"],
            })
        requests = [
            {
                "requestId": x["id"],
                "attemptId": x["attempt"],
                "node": x["node"],
                "generation": x["generation"],
                "state": x["state"],
                "feeStatus": x["fee_status"],
                "feeCents": x["fee_cents"],
                "mode": x["mode"],
                "reservedFeeCents": x["ceiling"] if x["fee_status"] in {"pending", "unknown", "unreported"} else None,
                "feeEvidence": {"billLine": x["bill_line"], "actor": x["fee_actor"],
                                "evidence": x["evidence"], "recordedAt": x["recorded"]}
                                if x["bill_line"] else None,
                "sessionId": x["session"],
                "callId": x["call"],
                "reason": json.loads(x["detail"]).get("reason", ""),
                "callIds": json.loads(x["detail"]).get("callIds", []),
                "turnId": json.loads(x["detail"]).get("turnId"),
                "usage": json.loads(x["detail"]).get("usage"),
                "route": receipt_route(json.loads(x["detail"]).get("route") or {}),
                "modelAttemptId": json.loads(x["detail"]).get("modelAttemptId"),
                "promptVersion": json.loads(x["detail"]).get("promptVersion"),
                "promptSha256": json.loads(x["detail"]).get("promptSha256"),
                "model": json.loads(x["detail"]).get("model"),
                "afterSeq": json.loads(x["detail"]).get("afterSeq"),
                "processTreeEnded": x["process_ended"] == 1,
            }
            for x in db.execute(
                """SELECT q.*,a.node,a.generation,a.mode,f.bill_line,f.actor fee_actor,f.evidence,f.recorded,l.ceiling
                   FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
                   LEFT JOIN work_run_fee_entry f ON f.request=q.id
                   LEFT JOIN work_run_fee_limit l ON l.request=q.id WHERE a.run=? ORDER BY q.rowid""",
                (rid,),
            )
        ]
        events = [
            {
                "id": v["id"],
                "node": v["node"],
                "attemptId": v["attempt"],
                "kind": v["kind"],
                "detail": json.loads(v["detail"]),
                "created": v["created"],
            }
            for v in db.execute(
                "SELECT * FROM work_run_event WHERE run=? ORDER BY id", (rid,)
            )
        ]
        stages = {e["attemptId"]: e["detail"] for e in events if e["kind"] == "execute_requested"}
        released = {e["attemptId"]: e["created"] for e in events if e["kind"] == "dispatch_authorized"}
        for req in requests:
            info = stages.get(req["attemptId"], {})
            req["stageManifestId"] = info.get("stageManifestId")
            if info.get("cover"):
                req["cover"] = info["cover"]
            req["planRevision"] = info.get("revision")
            req["admission"] = {
                "budgetCents": info.get("budgetCents"),
                "bindingGeneration": info.get("bindingGeneration"),
                "controlEpoch": info.get("controlEpoch"),
                "authorizedAt": released.get(req["attemptId"]),
                "model": info.get("model"),
                "ceiling": (info.get("modelFeeLimit") or {}).get("ceiling"),
                "substitutedFor": (info.get("modelFeeLimit") or {}).get("primary"),
            } if info else None
        scheduler.describe(self, db, r, nodes)
        queue = plan.queue(db, r)
        if contract and r["state"] == "active":
            from .work_run_executor import model_authorization
            conf = model_authorization(self.directory.root, r["account"])
            queue["primaryModel"] = conf.get("model")
            queue["choices"] = work_composition.options(conf, contract["bindingGeneration"])
        try:
            require_dispatch(self.directory.root)
        except HTTPException as error:
            queue["fence"] = str(error.detail)
        if r["state"] == "active":
            try:
                limit = self.model_admission(db, r)
                if limit:
                    queue["model"]["ceiling"] = limit["ceiling"]
            except HTTPException as error:
                queue["model"]["wait"] = str(error.detail)
                for node in nodes:
                    if node["kind"] == "copy" and node.get("reserved"):
                        node["reserved"]["wait"] = str(error.detail)
        leases = {a["attemptId"]: a["lastLeaseUntil"] for a in attempts}
        late = {e["attemptId"]: e["detail"] for e in events if e["kind"] == "late_evidence"}
        for node in nodes:
            aid = node["attemptId"]
            if node["state"] in {"claimed", "running"}:
                node["leaseUntil"] = leases.get(aid)
            if node["state"] == "complete":
                node["lateArtifact"] = self.artifact_info(db, late.get(aid, {}).get("artifactId"))
            node["stageManifestId"] = stages.get(aid, {}).get("stageManifestId")
            node["requestWait"] = next((q["requestId"] for q in requests if q["node"] == node["key"]
                                        and (q["state"] in {"dispatching","running","unknown","stop_requested"}
                                             or q["feeStatus"] in {"pending", "unknown"})), None)
        snapshots = {e["detail"]["revision"]: e["detail"] for e in events
                     if e["kind"] in {"admitted", "plan_revised"} and "graph" in e["detail"]}
        for entry in plans:
            snapshot = snapshots.get(entry["revision"], {})
            entry["steps"] = snapshot.get("steps", {})
            entry["actor"] = snapshot.get("actor")
            entry["answer"] = snapshot.get("answer")
            entry["graph"] = snapshot.get("graph")
            entry["supplementManifestId"] = snapshot.get("supplementManifestId")
            entry["newMaterials"] = snapshot.get("newMaterials", [])
            entry["reused"] = snapshot.get("reused", [])
            entry["invalidated"] = snapshot.get("invalidated", [])
        return {
            "origin": snapshots.get(1, {}).get("origin"),
            "outcomes": plan.outcome_links(db, r, contract["bindingGeneration"])
                        if contract and self.directory.get(r["account"])["bindingGeneration"] == contract["bindingGeneration"] else [],
            "cancelled": next((e["detail"] for e in events if e["kind"] == "cancelled"), None),
            "queue": queue,
            "control": plan.control(db, rid),
            "brief": plan.changes(db, r),
            "previousRun": snapshots.get(1, {}).get("previousRun"),
            "comparison": snapshots.get(1, {}).get("comparison"),
            "carried": snapshots.get(1, {}).get("carried", []),
            "baselineReason": snapshots.get(1, {}).get("reason", ""),
            "successor": next((e["detail"]["successor"] for e in events if e["kind"] in {"superseded", "continued"} and e["detail"].get("successor")), None),
            "fees": plan.fees(db, r["work"]),
            "id": rid,
            "accountId": r["account"],
            "workId": r["work"],
            "generationContract": contract_summary(contract) if contract else None,
            "reservationId": r["reservation"],
            "compileId": r["compile"],
            "manifestId": plan.effective_manifest(db, r),
            "baselineManifestId": r["manifest"],
            "branch": r["branch"],
            "packageVersion": r["package"],
            "release": self.release_pin(db, rid),
            "methodVersion": r["method"],
            "assetId": r["asset"],
            "assetVersion": r["asset_version"],
            "revision": r["revision"],
            "budgetCents": r["budget"],
            "state": r["state"],
            "nodes": nodes,
            "plans": plans,
            "attempts": attempts,
            "requests": requests,
            "unreportedFees": sum(req["feeStatus"] == "unreported" for req in requests),
            "events": events,
        }

    def artifact(self, account, work, rid, node, candidate=None, historical=None, late=None):
        with self.db() as db:
            run = self.run(db, account, work, rid)
            # Historical adopted outputs remain accessible after allocation completion, subject to current material rights.
            read_compilation(self.directory, account, run["compile"])
            ctx = self.manifests.recover(account, plan.effective_manifest(db, run))
            work_generation.require_binding(self.directory, work_generation.snapshot(db, run))
            if not ctx["ready"]:
                fail("源材料或上下文字段不再可用")
            if late:
                item = self.late_artifact(db, run, node, late)
                return item["name"], item["mime"], item["content"]
            if historical:
                item = one(db, """SELECT a.* FROM work_run_artifact a WHERE a.run=? AND a.node=? AND a.id=?
                           AND EXISTS (SELECT 1 FROM work_run_event e WHERE e.run=a.run AND e.node=a.node
                           AND e.kind IN ('human_adopted','adopted') AND json_extract(e.detail,'$.artifactId')=a.id)""",
                           (rid, node, historical), "找不到该节点曾采用的原件")
                if sha256(item["content"]).hexdigest() != item["digest"]:
                    fail("历史产物摘要不一致")
                if item["attempt"]:
                    self.check_stage(db, run, item["attempt"])
                return item["name"], item["mime"], item["content"]
            if candidate:
                item = one(db, """SELECT a.* FROM work_run_artifact a
                    JOIN work_generation_check c ON c.artifact=a.id
                    WHERE a.run=? AND a.node=? AND a.id=? AND json_extract(c.report,'$.blocked')=1""",
                    (rid, node, candidate), "没有此候选结果")
                if sha256(item["content"]).hexdigest() != item["digest"]:
                    fail("原候选文件摘要不一致")
                if item["attempt"]:
                    self.check_stage(db, run, item["attempt"])
                return item["name"], item["mime"], item["content"]
            x = one(
                db,
                """SELECT a.* FROM work_run_node n JOIN work_run_artifact a ON a.id=n.artifact
                        WHERE n.run=? AND n.key=?""",
                (rid, node),
                "节点尚无已采用产物",
            )
            if sha256(x["content"]).hexdigest() != x["digest"]:
                fail("产物摘要不一致")
            if x["attempt"]:
                self.check_stage(db, run, x["attempt"])
            return x["name"], x["mime"], x["content"]

    @staticmethod
    def save_artifact(db, rid, node, attempt, name, mime, content):
        if not content or len(content) > 32 * 1024 * 1024:
            fail("实际产物字节必须在 1 至 32 MiB 范围内")
        artifact = uid()
        db.execute(
            "INSERT INTO work_run_artifact(id,run,node,attempt,name,mime,digest,content) VALUES(?,?,?,?,?,?,?,?)",
            (
                artifact,
                rid,
                node,
                attempt,
                name,
                mime,
                sha256(content).hexdigest(),
                content,
            ),
        )
        return artifact

    @staticmethod
    def finalize(db, rid):
        if db.execute("SELECT state FROM work_run WHERE id=?", (rid,)).fetchone()[0] in ("paused", "superseded"):
            return
        pending = db.execute(
            "SELECT 1 FROM work_run_node WHERE run=? AND state!='adopted' LIMIT 1",
            (rid,),
        ).fetchone()
        outstanding = db.execute(
            """SELECT 1 FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
                                  WHERE a.run=? AND (q.state IN ('dispatching','running','unknown','stop_requested')
                                  OR q.fee_status IN ('pending','unknown')) LIMIT 1""",
            (rid,),
        ).fetchone()
        state = (
            "active"
            if pending
            else "awaiting_reconciliation"
            if outstanding
            else "completed"
        )
        db.execute("UPDATE work_run SET state=? WHERE id=?", (state, rid))

    def require_dependencies(self, db, rid, node):
        keys = json.loads(node["dependencies"])
        if not keys:
            return
        nodes = plan.graph(db, rid)
        dependencies = {}
        for key in keys:
            if key in dependencies:
                continue
            if key not in nodes or nodes[key]["state"] != "adopted":
                fail("请先完成依赖节点 " + key)
            dependencies[key] = nodes[key]
            keys.extend(nodes[key]["dependsOn"])
        self.verify_reuse(db, db.execute("SELECT * FROM work_run WHERE id=?", (rid,)).fetchone(), dependencies)

    @staticmethod
    def unresolved(db, rid, node):
        return db.execute(
            """SELECT 1 FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
                             WHERE a.run=? AND a.node=? AND (q.state IN ('dispatching','running','unknown','stop_requested')
                             OR q.fee_status IN ('pending','unknown')) LIMIT 1""",
            (rid, node),
        ).fetchone()

    def verify_reuse(self, db, run, nodes):
        for attempt in plan.verify_artifacts(db, run["id"], nodes):
            self.check_stage(db, run, attempt)

    def control_run(self, db, r, data):
        rid = r["id"]
        if data.get("expectedEpoch") != plan.control(db, rid)["epoch"]:
            fail("暂停或恢复记录已变化，请刷新")
        if not (data.get("reason") or "").strip():
            raise HTTPException(422, "请说明本次操作原因")
        if data["action"] == "cancel":
            if r["state"] not in {"paused", "superseded"}:
                fail("请先暂停原运行并确认资源状态")
            if db.execute("SELECT 1 FROM work_run_event WHERE run=? AND kind='cancelled'", (rid,)).fetchone():
                fail("此运行已取消")
            if any(self.unresolved(db, rid, k) for k in plan.graph(db, rid)):
                fail("原操作尚未结清，请先按原请求停止或核查")
            scheduler.retire(self, db, rid, "原运行取消")
            # Use the ledger's existing closed-without-delivery state for downstream consumers.
            db.execute("UPDATE work_run SET state='superseded' WHERE id=?", (rid,))
            kind = "cancelled"
        elif data["action"] == "pause":
            if r["state"] not in {"active", "awaiting_reconciliation"}:
                fail("仅可暂停在制运行")
            scheduler.retire(self, db, rid, "运行暂停")
            # A claim without a dispatch must not cross the pause boundary.
            plan.reset(db, rid, [k for k, n in plan.graph(db, rid).items() if n["state"] == "claimed"])
            db.execute("UPDATE work_run SET state='paused' WHERE id=?", (rid,))
            kind = "paused"
        else:
            if r["state"] != "paused":
                fail("请先确认暂停状态")
            reservation, _, _ = self.admitted(db, r)
            plan.check_budget(db, r, r["budget"], reservation["cents"])
            self.verify_reuse(db, r, plan.graph(db, rid))
            require_dispatch(self.directory.root)
            db.execute("UPDATE work_run SET state='active' WHERE id=?", (rid,))
            self.finalize(db, rid)
            kind = "resumed"
        self.event(db, rid, None, None, kind, {"reason": data["reason"], "revision": r["revision"]})

    def revise(self, db, r, data):
        rid = r["id"]
        key = data.get("addNode", "")
        operation = data.get("change") or "add"
        if not data.get("evidence", "").strip():
            raise HTTPException(422, "请填写修订依据")
        nodes = plan.graph(db, rid)
        budget = data.get("budgetCents")
        if budget is None:
            budget = r["budget"]
        reservation, _, _ = self.admitted(db, r)
        plan.check_budget(db, r, budget, reservation["cents"])
        release = self.release_pin(db, rid)
        if release and budget > release["reservedFen"]:
            fail("修订预算不能超过本次试用的冻结预留")
        affected = []
        added = []
        supplement = None
        additions = []
        steps = plan.settings(db, rid)
        if operation in {"ask", "cover"}:
            key = data["node"]
            manifest = self.manifests.recover(r["account"], plan.effective_manifest(db, r))
            affected = plan.update_step(db, r, nodes, steps, data, manifest, self.directory)
        elif operation in {"supplement", "answer"}:
            supplement = data.get("supplementManifestId")
            if not supplement:
                fail("请选择含新增素材的上下文清单")
            if any(n["state"] in {"claimed", "running", "unknown", "stop_requested", "complete", "handoff"}
                   or self.unresolved(db, rid, k) for k, n in nodes.items()):
                fail("请先完成交接或核查在途请求，再追加材料")
            before = self.manifests.recover(r["account"], plan.effective_manifest(db, r))
            _, _, after = self.admission(db, r["account"], r["work"], r["compile"], supplement, r["branch"], r)
            additions = plan.require_supplement(before, after)
            if operation == "answer":
                if not any(x["kind"] == "asset" and x["key"] == data.get("coverAssetId") for x in additions):
                    fail("补图必须选用新增图片")
                key = data["node"]
                affected = plan.update_step(db, r, nodes, steps, data, after, self.directory)
            else:
                if any(n["state"] == "needs_image" for n in nodes.values()):
                    fail("请按问题编号补图")
                affected = [k for k, n in nodes.items() if n["state"] != "adopted"]
            if not affected:
                fail("没有待处理步骤，请从原工作选择后续运行")
            if operation == "supplement":
                key = None
        elif operation == "budget":
            if budget == r["budget"]:
                fail("预算没有变化")
            key = None
        else:
            label = data.get("label", "").strip()
            if operation == "replace":
                key = data.get("node", "")
                if key not in nodes:
                    fail("待修改的节点不存在")
            elif key in nodes:
                fail("计划已存在同名节点")
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,48}", key) or not label:
                raise HTTPException(422, "请填写节点标识及名称")
            deps = list(dict.fromkeys(data.get("dependsOn", [])))
            affected = plan.impact(nodes, key, deps)
            if operation == "replace":
                if any(nodes[k]["state"] == "needs_image" for k in affected):
                    fail("请先回答受影响的补图问题")
                plan.reset(db, rid, affected)
                db.execute("UPDATE work_run_node SET label=?,dependencies=? WHERE run=? AND key=?",
                           (label, encode(deps), rid, key))
            else:
                added = [key]
                self.add_node(db, rid, key, label, data.get("nodeKind") or "copy", deps)
        updated = plan.graph(db, rid)
        self.verify_reuse(db, r, updated)
        reused, invalidated = [], []
        for name, node in nodes.items():
            if node["artifactId"]:
                item = {"node": name, "label": node["label"], "generation": node["generation"],
                        "artifact": self.artifact_info(db, node["artifactId"])}
                (invalidated if name in affected else reused).append(item)
        revision = r["revision"] + 1
        db.execute("INSERT INTO work_run_plan VALUES(?,?,?,?,?,?,?,?)",
                   (rid, revision, r["revision"], data["evidence"], encode(added), encode(affected), budget, stamp()))
        db.execute("UPDATE work_run SET budget=?,revision=? WHERE id=?", (budget, revision, rid))
        self.finalize(db, rid)
        scheduler.retire(self, db, rid, "计划已修订")
        self.event(db, rid, key, None, "plan_revised", {
            "evidence": data["evidence"], "previous": r["revision"], "revision": revision,
            "affected": affected, "budgetDelta": budget - r["budget"], "graph": updated,
            "reused": reused, "invalidated": invalidated, "change": operation,
            "steps": steps, "actor": data.get("actor"), "answer": data.get("questionId") if operation == "answer" else None,
            "supplementManifestId": supplement, "newMaterials": additions,
        })

    @staticmethod
    def human_bytes(node, data):
        if node["kind"] == "cover":
            try:
                raw = base64.b64decode(data.get("contentBase64") or "", validate=True)
                with Image.open(BytesIO(raw)) as image:
                    mime = Image.MIME.get(image.format)
                    image.verify()
                if mime not in {"image/png", "image/jpeg"} or mime != data.get("mime"):
                    raise ValueError
            except (ValueError, OSError, Image.DecompressionBombError):
                raise HTTPException(
                    422, "人工封面需要可解码的 PNG/JPEG 原件和相符的 MIME"
                ) from None
            return (
                "human-cover.png" if mime == "image/png" else "human-cover.jpg",
                mime,
                raw,
            )
        content = (data.get("content") or "").strip()
        if not content:
            raise HTTPException(422, "请提供实际修改后的正文")
        return "human-body.md", "text/markdown", content.encode()

    def late_artifact(self, db, run, key, artifact):
        item = one(db, """SELECT a.*,q.id AS request,n.generation FROM work_run_artifact a
                       JOIN work_run_node n ON n.run=a.run AND n.key=a.node AND n.attempt=a.attempt
                       JOIN work_run_attempt t ON t.id=a.attempt AND t.generation=n.generation
                       JOIN work_run_request q ON q.attempt=t.id AND q.id=t.request
                       JOIN work_run_event e ON e.run=n.run AND e.node=n.key AND e.attempt=t.id
                       WHERE a.run=? AND a.node=? AND a.id=? AND e.kind='late_evidence'
                       AND q.state='completed' AND n.state='complete'
                       AND json_extract(e.detail,'$.artifactId')=a.id
                       AND json_extract(e.detail,'$.artifactSha256')=a.digest""",
                   (run["id"], key, artifact), "原结果已处理或执行代次发生变化")
        if sha256(item["content"]).hexdigest() != item["digest"]:
            fail("迟到产物摘要已变化，请核查原请求")
        self.check_stage(db, run, item["attempt"])
        return item

    def accept_late(self, db, r, node, data):
        rid, key = r["id"], node["key"]
        if (data.get("generation") != node["generation"] or node["state"] != "complete"
                or not data.get("actor", "").strip() or not data.get("reason", "").strip()):
            fail("请核对原代次与产物，填写接管人及依据")
        self.admitted(db, r)
        self.require_dependencies(db, rid, node)
        control.require_plan(db, r, node)
        item = self.late_artifact(db, r, key, data.get("lateArtifact"))
        terms = control.event(db, item["attempt"])
        if terms.get("inputs") and terms["inputs"] != control.fingerprint(db, r, node):
            fail("节点输入已变化，不能直接接管原产物")
        check = work_generation.check_node(db, r, node, item["id"], item["name"], item["content"])
        generation = node["generation"] + 1
        blocked = bool(check and check["blocked"])
        db.execute("""UPDATE work_run_node SET generation=?,actor=?,attempt=NULL,state=?,artifact=?
                      WHERE run=? AND key=?""",
                   (generation, data["actor"], "failed" if blocked else "adopted",
                    None if blocked else item["id"], rid, key))
        self.event(db, rid, key, item["attempt"], "candidate_saved" if blocked else "adopted", {
            "artifactId": item["id"], "artifactSha256": item["digest"], "actor": data["actor"],
            "reason": data["reason"], "sourceGeneration": node["generation"], "generation": generation,
            "requestId": item["request"], "recovered": True, "revision": r["revision"]})
        self.finalize(db, rid)

    def withdraw_claim(self, db, node, data):
        if node["state"] != "claimed":
            return
        changed = db.execute(
            """UPDATE work_run_attempt SET state='withdrawn_before_dispatch'
               WHERE id=? AND run=? AND node=? AND generation=? AND state='claimed'
               AND NOT EXISTS(SELECT 1 FROM work_run_request WHERE attempt=?)""",
            (node["attempt"], node["run"], node["key"], node["generation"], node["attempt"]),
        )
        if changed.rowcount != 1:
            fail("领取记录与节点不一致，请刷新并核查原请求")
        self.event(db, node["run"], node["key"], node["attempt"], "withdrawn_before_dispatch",
                   {"reason": data.get("reason") or "", "action": data["action"], "generation": node["generation"]})

    def local_command(self, db, r, node, data):
        action = data["action"]
        rid = r["id"]
        key = node["key"]
        if node["state"] == "needs_image":
            fail("请先在计划中补答对应图片问题")
        if action in {"handoff", "retry", "claim"}:
            expected = data.get("expectedGeneration")
            if expected is None:
                expected = data.get("generation")
            if expected is not None and expected != node["generation"]:
                fail("节点已由其他操作更新，请刷新后核对当前代次")
        if action in {"enqueue", "dequeue"}:
            scheduler.command(self, db, r, node, data)
        elif action == "accept_late":
            self.accept_late(db, r, node, data)
        elif action == "claim":
            control.require_plan(db, r, node)
            reservation, _, _ = self.admitted(db, r)
            plan.check_budget(db, r, r["budget"], reservation["cents"])
            self.require_dependencies(db, rid, node)
            require_dispatch(self.directory.root)
            if not data.get("actor", "").strip():
                raise HTTPException(422, "需指定领取者")
            node = scheduler.expire(self, db, node)
            if node["state"] != "pending":
                fail("当前节点尚不可领取，请核查原尝试或局部重试")
            if self.unresolved(db, rid, key):
                fail("原请求或费用未核清，不能重新领取")
            decision = scheduler.claim(self, db, r, node, data)
            aid, request_id = uid(), uid()
            generation = node["generation"] + 1
            db.execute(
                "INSERT INTO work_run_attempt VALUES(?,?,?,?,?,?,'claimed',?,'','',?)",
                (
                    aid,
                    rid,
                    key,
                    generation,
                    data["actor"],
                    time.time() + data.get("leaseSeconds", 300),
                    request_id,
                    stamp(),
                ),
            )
            db.execute(
                "UPDATE work_run_node SET attempt=?,generation=?,actor=?,state='claimed' WHERE run=? AND key=?",
                (aid, generation, data["actor"], rid, key),
            )
            if decision:
                db.execute("""UPDATE work_run_queue SET closed='claimed',attempt=?,taken=? WHERE id=?""",
                           (aid, time.time(), decision["ticketId"]))
            self.event(
                db,
                rid,
                key,
                aid,
                "claimed",
                {"generation": generation, "requestId": request_id, **({"queue": decision} if decision else {}),
                 **control.claim_terms(db, r, node)},
            )
        elif action == "renew":
            self.admitted(db, r)
            old = one(
                db,
                "SELECT * FROM work_run_attempt WHERE id=?",
                (node["attempt"],),
                "无可续租尝试",
            )
            if (
                node["state"] not in {"claimed", "running"}
                or old["generation"] != data.get("generation")
                or old["lease_until"] <= time.time()
                or old["actor"] != data.get("actor")
                or control.obsolete(db, r, node, control.event(db, old["id"], "claimed"))
            ):
                fail("租约已失效或不属于当前领取者")
            db.execute(
                "UPDATE work_run_attempt SET lease_until=? WHERE id=?",
                (time.time() + data.get("leaseSeconds", 300), old["id"]),
            )
        elif action == "retry":
            if node["state"] not in {
                "failed",
                "stopped",
                "claimed",
                "handoff",
            } or self.unresolved(db, rid, key):
                fail("原请求仍待核查或节点已采用，不能重复执行")
            if not (data.get("reason") or "").strip():
                raise HTTPException(422, "请填写局部重试理由")
            self.admitted(db, r)
            self.withdraw_claim(db, node, data)
            db.execute(
                "UPDATE work_run_node SET state='pending',attempt=NULL,actor=NULL,generation=generation+1 WHERE run=? AND key=?",
                (rid, key),
            )
            self.event(
                db, rid, key, node["attempt"], "retry", {"reason": data["reason"]}
            )
        elif action == "handoff":
            scheduler.retire(self, db, rid, "交接人工", key)
            if (
                node["state"] == "adopted"
                or not data.get("actor", "").strip()
                or not (data.get("reason") or "").strip()
            ):
                fail("交接须指定操作人、原因及未采用节点")
            self.admitted(db, r)
            self.require_dependencies(db, rid, node)
            self.withdraw_claim(db, node, data)
            db.execute(
                "UPDATE work_run_node SET state='handoff',attempt=NULL,actor=?,generation=generation+1 WHERE run=? AND key=?",
                (data["actor"], rid, key),
            )
            self.event(
                db,
                rid,
                key,
                node["attempt"],
                "handoff",
                {"actor": data["actor"], "reason": data["reason"], "generation": node["generation"] + 1},
            )
        elif action == "human":
            if type(data.get("generation")) is not int or data["generation"] != node["generation"]:
                fail("交接代次已变化，请刷新并核对当前接管内容")
            self.admitted(db, r)
            self.require_dependencies(db, rid, node)
            if (
                node["state"] != "handoff"
                or not data.get("actor", "").strip()
                or node["actor"] != data["actor"]
                or not data.get("changes", "").strip()
                or data.get("minutes", 0) < 1
            ):
                fail("请由原交接人填写实际改动及有效耗时")
            name, mime, content = self.human_bytes(node, data)
            artifact = self.save_artifact(db, rid, key, None, name, mime, content)
            check = work_generation.check_node(db, r, node, artifact, name, content)
            if check and check["blocked"]:
                self.event(db, rid, key, None, "candidate_saved", {
                    "artifactId": artifact, "generation": node["generation"], "actor": data["actor"],
                    "changes": data["changes"], "minutes": data["minutes"], "digest": check["digest"],
                })
                return
            db.execute(
                "UPDATE work_run_node SET state='adopted',artifact=?,changes=?,minutes=? WHERE run=? AND key=?",
                (artifact, data["changes"], data["minutes"], rid, key),
            )
            self.event(
                db,
                rid,
                key,
                None,
                "human_adopted",
                {
                    "actor": data["actor"],
                    "changes": data["changes"],
                    "generation": node["generation"],
                    "minutes": data["minutes"],
                    "artifactId": artifact,
                    "artifactSha256": sha256(content).hexdigest(),
                    "release": self.release_pin(db, rid),
                },
            )
            self.finalize(db, rid)
        else:
            raise HTTPException(422, "未知的节点操作")

    def record_fee(self, account, work, rid, data):
        """Record a human-checked invoice line without retrying the original executor."""
        if data.get("accountId") != account or data.get("confirmed") is not True:
            fail("请核对原请求的账号与账单")
        amount = data["feeCents"]
        if type(amount) is not int or not 0 <= amount <= 10**12:
            fail("实际费用须为非负整数分")
        with running_writer(self.directory.root), self.db() as db:
            r = self.run(db, account, work, rid)
            old, signature = self.command_seen(db, account, work, rid, dict(data, action="record_fee"))
            if old:
                return self.view(db, r)
            request = db.execute(
                """SELECT q.* FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
                   WHERE a.run=? AND a.node=? AND a.generation=? AND a.mode='dsh' AND a.request=q.id AND q.id=?""",
                (rid, data["node"], data["generation"], data["requestId"]),
            ).fetchone()
            if not request or request["state"] not in ("completed", "failed", "stopped"):
                fail("原请求身份不符或结果未确认，请先核查原请求")
            values = (request["id"], data["billLine"], amount, data["actor"], data["evidence"])
            previous = db.execute(
                "SELECT request,bill_line,cents,actor,evidence FROM work_run_fee_entry WHERE request=? OR bill_line=?",
                values[:2],
            ).fetchall()
            if previous:
                if len(previous) != 1 or tuple(previous[0]) != values:
                    fail("同一请求或账单明细已有不同记录，请核查原账单")
            else:
                if request["fee_status"] != "unreported" or request["fee_cents"] is not None:
                    fail("仅可为已确认且未报账的模型请求补账")
                db.execute("INSERT INTO work_run_fee_entry VALUES(?,?,?,?,?,?)", (*values, stamp()))
                db.execute("UPDATE work_run_request SET fee_status='operator_reported',fee_cents=? WHERE id=?",
                           (amount, request["id"]))
                self.event(db, rid, data["node"], request["attempt"], "fee_recorded",
                           dict(requestId=request["id"], feeCents=amount, billLine=data["billLine"], actor=data["actor"]))
            self.save_command(db, account, work, rid, data["commandId"], signature)
            return self.view(db, r)

    def model_admission(self, db, r, choice=None):
        """Reserve a trusted per-call ceiling when allowing more than one unbilled response."""
        from .work_run_executor import model_fee_limit

        generation = self.directory.get(r["account"])["bindingGeneration"] if choice else None
        limit = model_fee_limit(self.directory.root, r["account"], choice, generation)
        outstanding = spent = 0
        for previous in db.execute(
            """SELECT q.state,q.fee_status,q.fee_cents,a.mode,l.ceiling
               FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
               JOIN work_run p ON p.id=a.run LEFT JOIN work_run_fee_limit l ON l.request=q.id
               WHERE p.work=? AND p.account=?""", (r["work"], r["account"]),
        ):
            if previous["mode"] == "dsh":
                if (previous["state"] not in ("completed", "stopped", "failed")
                        or previous["fee_status"] in ("unknown", "pending")):
                    fail("原模型请求或费用结果未知，请先核查原请求")
                if previous["fee_status"] == "unreported":
                    if not limit or previous["ceiling"] is None:
                        fail("原模型请求尚未报账，请在原请求与费用中登记账单明细")
                    spent += previous["ceiling"]
                    outstanding += 1
                elif previous["fee_status"] != "not_submitted" and previous["fee_cents"] is None:
                    fail("原模型请求缺少费用凭据，请先核查")
            if previous["fee_cents"] is not None:
                spent += previous["fee_cents"]
        if limit and outstanding >= limit["pendingLimit"]:
            fail("达到未报账模型请求上限，请先核对账单")
        if spent >= r["budget"] or limit and spent + limit["ceiling"] > r["budget"]:
            fail("已知费用与未核账预留后，原工作没有足够模型预算")
        return limit

    def prepare(self, account, work, rid, data):
        with self.db() as db:
            r = self.run(db, account, work, rid)
            old, signature = self.command_seen(db, account, work, rid, data)
            if old:
                retry = control.replay(db, r, data)
                return (None, retry) if retry else (self.view(db, r), None)
            action = data["action"]
            if action not in {"stop", "reconcile"}:
                if (action in {"revise", "pause", "resume", "accept_late", "cancel"} or data.get("expectedRevision") is not None
                        ) and data.get("expectedRevision") != r["revision"]:
                    fail(f"计划版本冲突，当前为 v{r['revision']}，请刷新后核对变更")
                if data.get("expectedEpoch") is not None and data["expectedEpoch"] != plan.control(db, rid)["epoch"]:
                    fail("暂停或恢复记录已变化，请刷新")
                if r["state"] == "completed" or (r["state"] == "superseded" and action != "cancel"):
                    fail("原运行已结束，请从原工作开启后续运行")
                if r["state"] == "paused" and action not in {"resume", "revise", "cancel"}:
                    fail("运行已暂停，请核对后恢复")
            if action in {"pause", "resume", "cancel"}:
                self.control_run(db, r, data)
            elif action == "revise":
                self.revise(db, r, data)
            else:
                n = one(
                    db,
                    "SELECT * FROM work_run_node WHERE run=? AND key=?",
                    (rid, data.get("node")),
                    "未找到指定计划节点",
                )
                if action in {"execute", "stop", "reconcile"}:
                    if action == "execute" and data.get("generation") is None:
                        fail("执行必须提供实际领取的代次")
                    gen = (
                        data.get("generation")
                        if data.get("generation") is not None
                        else n["generation"]
                    )
                    a = one(
                        db,
                        "SELECT * FROM work_run_attempt WHERE run=? AND node=? AND generation=?",
                        (rid, n["key"], gen),
                        "找不到原节点的请求代次",
                    )
                    fee_limit = None
                    stage_id = None
                    if action == "execute":
                        control.require_claim(db, r, n, a)
                        self.require_dependencies(db, rid, n)
                        reservation, _, manifest = self.admitted(db, r)
                        plan.check_budget(db, r, r["budget"], reservation["cents"])
                        mode = data.get("mode") or (
                            "local" if n["kind"] == "cover" else "dsh"
                        )
                        if (n["kind"] == "cover" and mode == "dsh") or (n["kind"] == "copy" and mode == "local"):
                            fail("执行方式与步骤能力不符，请重新选择")
                        fault = data.get("fault") or ""
                        if n["kind"] == "copy" and self.release_pin(db, rid):
                            fail("限域试用正文须人工交接并记录成稿的实际改动")
                        if n["kind"] == "copy" and mode == "dsh":
                            work_composition.require_guard(db, rid)
                            fee_limit = self.model_admission(db, r, data.get("routeChoice"))
                        elif data.get("routeChoice"):
                            fail("替代通道只适用于正文模型")
                        if fault not in {"", "none"} or mode == "simulation":
                            import os

                            if os.environ.get("SUPERMARKETING_RUN_FIXTURES") != "1":
                                raise HTTPException(
                                    403, "模拟执行只允许显式启用的隔离实例"
                                )
                        require_dispatch(self.directory.root)
                        if n["kind"] == "cover" or mode == "dsh":
                            plan.check_capacity(db, account, n["kind"], current=a["request"])
                            scheduler.require_order(db, account, n["kind"], a["id"])
                        if manifest.get("manifestId"):
                            purpose = "outbound" if n["kind"] == "copy" and mode == "dsh" else manifest["purpose"]
                            stage = self.manifests.stage(
                                account, manifest["manifestId"], rid, n["key"], r["revision"], purpose,
                                caused_by="plan_change" if r["revision"] > 1 else "execution",
                            )
                            if not stage["ready"] or stage["workId"] != work or stage["packageVersion"] != r["package"]:
                                fail("步骤上下文缺少授权或与本次运行不符")
                            stage_id = stage["manifestId"]
                        db.execute(
                            "INSERT INTO work_run_request VALUES(?,?,'dispatching','pending',NULL,NULL,NULL,0,'{}')",
                            (a["request"], a["id"]),
                        )
                        if fee_limit:
                            db.execute("INSERT INTO work_run_fee_limit VALUES(?,?,?)",
                                       (a["request"], fee_limit["model"], fee_limit["ceiling"]))
                        db.execute(
                            "UPDATE work_run_attempt SET state='running',mode=?,fault=? WHERE id=?",
                            (mode, fault, a["id"]),
                        )
                        db.execute(
                            "UPDATE work_run_node SET state='running' WHERE run=? AND key=?",
                            (rid, n["key"]),
                        )
                        from .work_run_executor import model_authorization

                        a = db.execute("SELECT * FROM work_run_attempt WHERE id=?", (a["id"],)).fetchone()
                        model = model_authorization(self.directory.root, account).get("model") if mode == "dsh" else None
                        if fee_limit:
                            model = fee_limit["model"]
                        self.event(db, rid, n["key"], a["id"], "execute_requested",
                                   {**control.handoff(db, r, n, a, stage_id, fee_limit, data["commandId"], model),
                                    "bindingGeneration": manifest.get("selection", {}).get("bindingGeneration")})
                    else:
                        if not db.execute(
                            "SELECT 1 FROM work_run_request WHERE id=?", (a["request"],)
                        ).fetchone():
                            # A merely claimed node was never handed to an executor.
                            if (
                                action == "stop"
                                and n["attempt"] == a["id"]
                                and n["state"] == "claimed"
                            ):
                                self.withdraw_claim(db, n, data)
                                db.execute(
                                    "UPDATE work_run_node SET state='pending',attempt=NULL,actor=NULL,generation=generation+1 WHERE run=? AND key=?",
                                    (rid, n["key"]),
                                )
                                self.save_command(
                                    db, account, work, rid, data["commandId"], signature
                                )
                                return self.view(db, r), None
                            fail("该尝试尚未提交，未产生外部请求")
                        if (
                            action == "stop"
                            and n["attempt"] == a["id"]
                            and n["state"] in {"running", "unknown"}
                        ):
                            db.execute(
                                "UPDATE work_run_node SET state='stop_requested' WHERE run=? AND key=?",
                                (rid, n["key"]),
                            )
                        self.event(db, rid, n["key"], a["id"], action + "_requested",
                                   {"requestId": a["request"], "generation": gen, "revision": r["revision"]})
                    ctx = control.context(db, r, n, a, action)
                    self.save_command(
                        db, account, work, rid, data["commandId"], signature
                    )
                    return None, ctx
                self.local_command(db, r, n, data)
            self.save_command(db, account, work, rid, data["commandId"], signature)
            return self.view(db, self.run(db, account, work, rid)), None

    def preflight(self, ctx, *, dispatch=False):
        """Last admission before an executor crosses the effect boundary."""
        with self.db() as db:
            rid = ctx["runId"]
            r = self.run(db, ctx["accountId"], ctx["workId"], rid)
            n = one(db, """SELECT n.*,a.lease_until FROM work_run_node n JOIN work_run_attempt a ON a.id=n.attempt
                           WHERE n.run=? AND n.key=? AND a.id=? AND a.request=?""",
                    (rid, ctx["node"], ctx["attemptId"], ctx["requestId"]), "原计划领取已失效")
            if (r["state"] != "active" or n["state"] != "running" or n["generation"] != int(ctx["generation"])
                    or n["lease_until"] <= time.time() or plan.control(db, rid)["epoch"] != ctx["controlEpoch"]):
                fail("工作已暂停或本次执行代次已失效")
            terms = control.require_intent(db, r, n, ctx)
            self.require_dependencies(db, rid, n)
            reservation, _, _ = self.admitted(db, r)
            plan.check_budget(db, r, r["budget"], reservation["cents"])
            require_dispatch(self.directory.root)
            if n["kind"] == "cover" or ctx["mode"] == "dsh":
                plan.check_capacity(db, r["account"], n["kind"], current=ctx["requestId"])
            self.check_stage(db, r, ctx["attemptId"])
            if ctx["mode"] == "dsh":
                from .work_run_executor import model_authorization, model_fee_limit

                work_composition.require_guard(db, rid)
                choice = (terms.get("modelFeeLimit") or {}).get("choice")
                generation = self.directory.get(r["account"])["bindingGeneration"] if choice else None
                actual = model_fee_limit(self.directory.root, r["account"], choice, generation)
                model = actual["model"] if actual else model_authorization(self.directory.root, r["account"]).get("model")
                if (model != terms.get("model") or actual != terms.get("modelFeeLimit")
                        or dispatch and (not model or ctx.get("model") != model)):
                    fail("模型授权或费用上限已变化，请重新核对")
            if dispatch:
                if control.event(db, ctx["attemptId"], "dispatch_authorized"):
                    fail("原请求已放行，请核查原结果")
                updated = db.execute("""UPDATE work_run_request SET state='running'
                                        WHERE id=? AND attempt=? AND state IN ('dispatching','running')""",
                                     (ctx["requestId"], ctx["attemptId"]))
                if updated.rowcount != 1:
                    fail("原请求已停止或结果待核查")
                self.event(db, rid, n["key"], ctx["attemptId"], "dispatch_authorized",
                           {"requestId": ctx["requestId"], "revision": r["revision"],
                            "controlEpoch": terms["controlEpoch"], "generation": n["generation"]})

    def check_stage(self, db, r, aid):
        row = db.execute("""SELECT detail,node FROM work_run_event
                            WHERE run=? AND attempt=? AND kind='execute_requested' LIMIT 1""",
                         (r["id"], aid)).fetchone()
        terms = json.loads(row[0]) if row else {}
        mid = terms.get("stageManifestId")
        if mid:
            stage = self.manifests.recover(r["account"], mid)
            selected = stage.get("selection", {})
            if (not stage["ready"] or stage["state"] == "历史" or stage["workId"] != r["work"]
                    or selected.get("runId") != r["id"] or selected.get("stepId") != row["node"]
                    or selected.get("planRevision") != terms["revision"]):
                fail("原阶段上下文已失效")

    def load_executor_artifact(self, ctx, info):
        if not isinstance(info, dict):
            fail("执行器未产生实际产物")
        folder = (self.directory.root / "work-run-effects" / ctx["attemptId"]).resolve()
        path = Path(info.get("path", "")).resolve()
        if not path.is_relative_to(folder):
            from .recovery_fence import restored_artifact_path

            path = restored_artifact_path(self.directory.root, ctx["attemptId"], path)
        if (
            not path.is_relative_to(folder)
            or not path.is_file()
            or path.stat().st_size > 32 * 1024 * 1024
        ):
            fail("执行产物位置或大小无效")
        raw = path.read_bytes()
        if (
            not raw
            or len(raw) != info.get("size")
            or sha256(raw).hexdigest() != info.get("sha256")
        ):
            fail("执行产物字节与原凭据不符")
        return path.name, info.get("mime", "application/octet-stream"), raw

    def settle(self, ctx, receipt):
        rid = ctx["runId"]
        key = ctx["node"]
        aid = ctx["attemptId"]
        with self.db() as db:
            r = self.run(db, ctx["accountId"], ctx["workId"], rid)
            a = one(
                db,
                "SELECT * FROM work_run_attempt WHERE id=? AND run=?",
                (aid, rid),
                "原尝试不存在",
            )
            n = one(
                db,
                "SELECT * FROM work_run_node WHERE run=? AND key=?",
                (rid, key),
                "原节点不存在",
            )
            if (a["request"] != ctx["requestId"] or a["node"] != key or a["generation"] != ctx["generation"]
                    or r["manifest"] != ctx["manifestId"] or r["compile"] != ctx["compileId"]):
                fail("执行代次或原请求与工作账本不符")
            if any(
                str(receipt.get(field)) != str(ctx[field])
                for field in (
                    "accountId",
                    "workId",
                    "runId",
                    "node",
                    "generation",
                    "attemptId",
                    "requestId",
                    "manifestId",
                    "compileId",
                )
            ):
                fail("执行器回执与原始请求身份不符")
            terms = control.event(db, aid)
            if any(field in receipt and receipt[field] != terms.get(key) for field, key in (
                ("planRevision", "revision"), ("stageManifestId", "stageManifestId"), ("controlEpoch", "controlEpoch")
            )):
                fail("执行器回执与原计划或阶段不符")
            possible = bool(control.event(db, aid, "dispatch_authorized"))
            state, ended, fee, amount = control.receipt_terms(a, receipt, possible=possible)
            detail = {
                k: receipt[k]
                for k in (
                    "requestId",
                    "attemptId",
                    "state",
                    "feeStatus",
                    "feeCents",
                    "sessionId",
                    "callId",
                    "reason",
                    "processTreeEnded",
                    "pid",
                    "pgid",
                    "processIds",
                    "observedProcessIds",
                    "inputSha256",
                    "callIds",
                    "turnId",
                    "usage", "route",
                    "modelAttemptId",
                    "afterSeq",
                    "promptVersion",
                    "promptSha256",
                    "model",
                )
                if k in receipt
            }
            detail.update(state=state, feeStatus=fee)
            if amount is None:
                detail.pop("feeCents", None)
            previous = one(
                db,
                "SELECT * FROM work_run_request WHERE id=?",
                (a["request"],),
                "未登记原请求",
            )
            if previous["fee_status"] == "operator_reported":
                # An executor replay has the original unreported amount, not the later invoice.
                return self.view(db, r)
            # A slow polling response must not overwrite an already committed terminal fact.
            if previous["state"] in {"completed", "failed", "stopped"}:
                # A later fee observation may close an obligation, but must never replay adoption.
                if (previous["state"] == state and previous["fee_status"] in {"unknown", "pending"}
                        and fee not in {"unknown", "pending"}):
                    db.execute("UPDATE work_run_request SET fee_status=?,fee_cents=COALESCE(?,fee_cents) WHERE id=?",
                               (fee, amount, a["request"]))
                    self.event(db, rid, key, aid, "fee_reconciled", detail)
                    self.finalize(db, rid)
                    return self.view(db, self.run(db, r["account"], r["work"], rid))
                if previous["detail"] != encode(detail):
                    self.event(db, rid, key, aid, "superseded_receipt", detail)
                return self.view(db, r)
            db.execute(
                """UPDATE work_run_request SET state=?,fee_status=?,fee_cents=COALESCE(?,fee_cents),
                       session=COALESCE(?,session),call=COALESCE(?,call),process_ended=MAX(process_ended,?),detail=? WHERE id=?""",
                (
                    state,
                    fee,
                    amount,
                    receipt.get("sessionId"),
                    receipt.get("callId"),
                    int(ended),
                    encode(detail),
                    a["request"],
                ),
            )
            db.execute("UPDATE work_run_attempt SET state=? WHERE id=?", (state, aid))
            stale = control.late(db, r, n, a)
            stop_pending = n["state"] == "stop_requested" or (
                n["state"] == "unknown" and db.execute(
                    "SELECT 1 FROM work_run_event WHERE attempt=? AND kind='stop_requested'", (aid,)
                ).fetchone() is not None
            )
            if stale or (state == "completed" and stop_pending):
                evidence = {**detail, "generation": a["generation"], "revision": terms.get("revision"),
                            "controlEpoch": terms.get("controlEpoch"), "stageManifestId": terms.get("stageManifestId")}
                info = receipt.get("artifact")
                if isinstance(info, dict) and re.fullmatch(r"[a-f0-9]{64}", str(info.get("sha256", ""))):
                    evidence["reportedSha256"] = info["sha256"]
                # Never promote an expired or cancelled writer. Preserve exact bytes for a
                # separate takeover only while this node still owns the same attempt.
                same = n["attempt"] == aid and n["generation"] == a["generation"]
                if state == "completed" and same:
                    try:
                        self.admitted(db, r)
                        self.check_stage(db, r, aid)
                        name, mime, raw = self.load_executor_artifact(ctx, receipt.get("artifact"))
                        artifact = self.save_artifact(db, rid, key, aid, name, mime, raw)
                        evidence.update(artifactId=artifact, artifactSha256=sha256(raw).hexdigest())
                    except (HTTPException, OSError, ValueError) as error:
                        evidence["reason"] = str(error.detail) if isinstance(error, HTTPException) else "原件不可读取"
                self.event(
                    db,
                    rid,
                    key,
                    aid,
                    "late_evidence",
                    evidence,
                )
                if same and state == "unknown":
                    db.execute("UPDATE work_run_node SET state='unknown' WHERE run=? AND key=?", (rid, key))
                if same and state in {"completed", "failed", "stopped"}:
                    db.execute(
                        "UPDATE work_run_node SET state=? WHERE run=? AND key=?",
                        ("complete" if evidence.get("artifactId") else "failed", rid, key),
                    )
            elif state == "completed" and n["state"] != "adopted":
                try:
                    control.require_plan(db, r, n)
                    self.admitted(db, r)
                    self.check_stage(db, r, aid)
                    self.require_dependencies(db, rid, n)
                    name, mime, raw = self.load_executor_artifact(
                        ctx, receipt.get("artifact")
                    )
                    artifact = self.save_artifact(db, rid, key, aid, name, mime, raw)
                    check = work_generation.check_node(db, r, n, artifact, name, raw)
                    if check and check["blocked"]:
                        self.event(db, rid, key, aid, "candidate_saved",
                                   {"artifactId": artifact, "digest": check["digest"], "generation": n["generation"]})
                        fail("执行结果未满足本次要求，候选已保留，请转交人工修订")
                except (HTTPException, OSError, ValueError) as exc:
                    reason = str(
                        exc.detail
                        if isinstance(exc, HTTPException)
                        else "实际产物无法读取"
                    )
                    db.execute(
                        "UPDATE work_run_node SET state='failed' WHERE run=? AND key=?",
                        (rid, key),
                    )
                    self.event(
                        db,
                        rid,
                        key,
                        aid,
                        "adoption_rejected",
                        {**detail, "reason": reason},
                    )
                else:
                    db.execute(
                        "UPDATE work_run_node SET state='adopted',artifact=? WHERE run=? AND key=?",
                        (artifact, rid, key),
                    )
                    self.event(
                        db, rid, key, aid, "adopted",
                        {**detail, "artifactId": artifact, "artifactSha256": sha256(raw).hexdigest(),
                         "release": self.release_pin(db, rid)}
                    )
                    self.finalize(db, rid)
            elif n["state"] != "adopted":
                db.execute(
                    "UPDATE work_run_node SET state=? WHERE run=? AND key=?",
                    ("stop_requested" if stop_pending and state == "running" else state, rid, key),
                )
                self.event(db, rid, key, aid, "receipt", detail)
            self.finalize(db, rid)
            return self.view(db, self.run(db, ctx["accountId"], ctx["workId"], rid))
