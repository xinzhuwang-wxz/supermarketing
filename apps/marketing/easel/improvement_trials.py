"""Versioned, blinded, account-limited comparisons sourced from immutable feedback reports."""

from contextlib import contextmanager
from hashlib import sha256
import json
import math
import secrets
from statistics import mean
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .account_packages import AccountPackages, FIELDS
from .feedback_observations import Feedback, checksum, now
from .manual_deliveries import encoded
from .method_canvas import read_compilation
from .operating_accounts_api import selected_account


class Scoped(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID


class Proposal(Scoped):
    proposalKey: str = Field(min_length=1, max_length=180)
    reportId: UUID
    publicationId: UUID
    questionId: UUID | None = None
    memoryId: UUID | None = None
    memoryRevision: int | None = Field(default=None, ge=1)
    trigger: Literal["edits", "routing-miss", "shot-gap", "single-exposure", "single-observation"]
    gap: str = Field(min_length=1, max_length=2000)
    author: str = Field(min_length=1, max_length=120)
    targetType: Literal["package", "method"]
    field: str = Field(min_length=1, max_length=80)
    candidateValue: str = Field(min_length=1, max_length=4000)
    budgetFen: int = Field(ge=0, le=10**10, strict=True)
    stopCondition: str = Field(min_length=1, max_length=1000)


class EvidenceFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=2, max_length=1_000_000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Freeze(Scoped):
    proposalId: UUID
    experimentKey: str = Field(min_length=1, max_length=120)
    standardVersion: str = Field(min_length=1, max_length=120)
    group: str = Field(min_length=1, max_length=100)
    classification: Literal["synthetic", "measured"]
    baselineModel: str = Field(min_length=1, max_length=180)
    candidateModel: str = Field(min_length=1, max_length=180)
    baselineConditions: str = Field(min_length=1, max_length=4000)
    candidateConditions: str = Field(min_length=1, max_length=4000)
    contract: EvidenceFile
    allocation: EvidenceFile
    packets: EvidenceFile
    baselineScores: EvidenceFile
    candidateDrafts: dict[str, str] = Field(min_length=1, max_length=500)
    materialDigests: dict[str, str] = Field(min_length=1, max_length=500)


class Grade(BaseModel):
    model_config = ConfigDict(extra="forbid")
    packetId: UUID
    score: int = Field(ge=0, le=100, strict=True)
    firstPass: bool = Field(strict=True)
    adopted: bool = Field(strict=True)
    minutes: float = Field(ge=0, le=100000, allow_inf_nan=False)
    costFen: int | None = Field(ge=0, le=10**10, strict=True)
    factErrors: int = Field(ge=0, le=10000, strict=True)
    rightsErrors: int = Field(ge=0, le=10000, strict=True)


class Grades(Scoped):
    standardSha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=2000)
    grades: list[Grade] = Field(min_length=1, max_length=10000)


class Decide(Scoped):
    standardSha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    actor: str = Field(min_length=1, max_length=120)


def fail(message):
    raise HTTPException(409, message)


def invalid(message):
    raise HTTPException(422, message)


def read_file(f):
    if sha256(f.text.encode()).hexdigest() != f.sha256:
        invalid("冻结文件的原始字节摘要不一致")
    try:
        return json.loads(f.text)
    except (ValueError, TypeError):
        invalid("冻结文件不是可读 JSON")


def bounds(data, metric):
    row = data[metric]
    values = {
        key: float(row[key])
        for key in ("baseline_mean", "upper_limit", "minimum_improvement")
    }
    if (
        not all(math.isfinite(v) and v >= 0 for v in values.values())
        or values["minimum_improvement"] <= 0
        or values["upper_limit"] < values["baseline_mean"]
    ):
        invalid("标准中的成本或返工上下界无效")
    return values


def freeze_inputs(req):
    if (
        req.baselineModel != req.candidateModel
        or req.baselineConditions != req.candidateConditions
    ):
        invalid("基线与候选须固定同一模型、材料条件、任务及预算")
    contract, key, packets, base = map(
        read_file, (req.contract, req.allocation, req.packets, req.baselineScores)
    )
    try:
        group = contract["groups"][req.group]
        required = int(group["units"])
        repeats = int(contract["repeats"])
        floor = float(group["first_pass_floor"])
        if not 1 <= required <= 500 or not 1 <= repeats <= 20 or not 0 <= floor <= 1:
            invalid("独立样本数、重复次数或通过率无效")
        from datetime import datetime

        window = contract["window"]
        start, end = map(datetime.fromisoformat, window)
        if not start.tzinfo or not end.tzinfo or end <= start:
            invalid("观察窗必须带时区且结束晚于开始")
        limits = {
            m: bounds(group["thresholds"], m)
            for m in ("minutes_per_adopted", "fen_per_adopted")
        }
        if (contract.get("origin") == "synthetic") != (
            req.classification == "synthetic"
        ):
            invalid("合同的合成或实测来源与试验声明不一致")
        calibration = {r["task_id"] for r in key if r["scope"] == "calibration"}
        held = [r for r in key if r["scope"] == "holdout" and r["account"] == req.group]
        ids = {r["blind_id"] for r in held}
        tasks = {r["task_id"] for r in held}
        if len(ids) != len(held) or len(tasks) != len(held) or calibration & tasks:
            invalid("留出集重复或混入校准任务")
        if not calibration or len(held) != required or set(req.candidateDrafts) != ids:
            invalid("冻结独立留出样本与候选作品未逐项匹配")
        indexes = {p["blind_id"]: p for p in packets}
        if len(indexes) != len(packets) or not ids <= indexes.keys():
            invalid("盲包编号重复或原始任务包缺失")
        baseline = [r for r in base if r["blind_id"] in ids]
        pairs = {(r["blind_id"], r["repeat"]) for r in baseline}
        if len(baseline) != len(pairs) or pairs != {
            (i, n) for i in ids for n in range(1, repeats + 1)
        }:
            invalid("冻结基线观测未覆盖每件留出作品的全部重复")
        units = []
        for row in held:
            if not isinstance(row["cohort"], str) or not row["cohort"].strip():
                invalid("留出样本的分组名称须为非空文本")
            bid = row["blind_id"]
            p = indexes[bid]
            material = p["material"]
            digest = req.materialDigests.get(material, "")
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                invalid("缺实际材料版本 SHA-256")
            if (
                p["scope"] != "holdout"
                or not isinstance(p["draft"], str)
                or not p["draft"].strip()
                or not req.candidateDrafts[bid].strip()
            ):
                invalid("盲评需要成对的非空原稿及候选稿")
            if len(req.candidateDrafts[bid]) > 100000:
                invalid("单件候选稿过长")
            units.append(
                {
                    "unit": bid,
                    "task": row["task_id"],
                    "cohort": row["cohort"],
                    "brief": p["brief"],
                    "material": material,
                    "materialSha256": digest,
                    "baseline": p["draft"],
                    "candidate": req.candidateDrafts[bid],
                }
            )
        standard = {
            "version": req.standardVersion,
            "criterion": contract["rubric"],
            "group": req.group,
            "minimumIndependentUnits": required,
            "repeats": repeats,
            "window": window,
            "firstPassFloor": floor,
            "thresholds": limits,
            "factErrorLimit": 0,
            "rightsErrorLimit": 0,
            "sourceSha256": req.contract.sha256,
        }
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise HTTPException(
            422, "请核对冻结合同、组别、盲包、留出映射与基线记录结构"
        ) from exc
    if (
        sum(len(u["candidate"]) + len(u["baseline"]) for u in units) * repeats
        > 12_000_000
    ):
        invalid("该批盲评材料超过单次试验容量")
    return standard, units, baseline


def metrics(rows):
    adopted = sum(r["adopted"] for r in rows)
    unknown = sum(r["costFen"] is None for r in rows)
    return {
        "submitted": len(rows),
        "adopted": adopted,
        "firstPassRate": sum(r["firstPass"] for r in rows) / len(rows)
        if rows
        else None,
        "minutesPerAdoption": sum(r["minutes"] for r in rows) / adopted
        if adopted
        else None,
        "costPerAdoption": sum(r["costFen"] for r in rows) / adopted
        if adopted and not unknown
        else None,
        "knownCostFen": sum(r["costFen"] or 0 for r in rows),
        "unknownCosts": unknown,
        "meanBlindScore": mean(r["score"] for r in rows) if rows else None,
        "factErrors": sum(r["factErrors"] for r in rows),
        "rightsErrors": sum(r["rightsErrors"] for r in rows),
    }


def compare(standard, rows, budget):
    groups = {}
    repeats = standard["repeats"]
    by_arm = {
        arm: [r for r in rows if r["arm"] == arm] for arm in ("baseline", "candidate")
    }
    for arm, entries in by_arm.items():
        groups[arm] = {
            "total": metrics(entries),
            "byRepeat": [
                metrics([r for r in entries if r["repeat"] == i])
                for i in range(1, repeats + 1)
            ],
            "byCohort": {
                cohort: metrics([r for r in entries if r["cohort"] == cohort])
                for cohort in sorted({r["cohort"] for r in entries})
            },
        }
    candidate = groups["candidate"]["total"]
    if candidate["factErrors"] or candidate["rightsErrors"]:
        return "rejected", "候选出现事实或素材权利硬错误", groups
    if candidate["knownCostFen"] > budget:
        return "rejected", "候选总费用超过提案停止上限", groups
    required = standard["minimumIndependentUnits"]
    for group in groups.values():
        if any(
            r["submitted"] != required or not r["adopted"] or r["unknownCosts"]
            for r in group["byRepeat"]
        ):
            return "insufficient", "缺少独立作品、重复观测、采用分母或实际费用", groups
    if (
        groups["baseline"]["total"]["factErrors"]
        or groups["baseline"]["total"]["rightsErrors"]
    ):
        return "insufficient", "比较基线存在事实或权利问题", groups
    baseline = groups["baseline"]["byRepeat"]
    cand = groups["candidate"]["byRepeat"]
    if any(
        c["firstPassRate"] + 1e-12 < max(b["firstPassRate"], standard["firstPassFloor"])
        for b, c in zip(baseline, cand)
    ):
        return "rejected", "候选一稿通过率低于冻结基线", groups
    outcomes = []
    for field, key in [
        ("minutes_per_adopted", "minutesPerAdoption"),
        ("fen_per_adopted", "costPerAdoption"),
    ]:
        limit = standard["thresholds"][field]
        b = mean(r[key] for r in baseline)
        c = mean(r[key] for r in cand)
        if not math.isclose(b, limit["baseline_mean"], rel_tol=1e-9, abs_tol=1e-9):
            return "insufficient", "盲评基线与冻结条件下的参考观测不一致", groups
        if c > limit["upper_limit"] + 1e-9:
            return "rejected", "候选返工或费用超出冻结上限", groups
        outcomes.append(b - c + 1e-9 >= limit["minimum_improvement"])
    if not any(outcomes):
        return "rejected", "返工与费用均未达到最小可辨改善", groups
    return "passed", "无硬错误；一稿率不降，返工或费用达到冻结改善量", groups


def compiled_baseline(product, field):
    """Version zero is virtual. Only its frozen compilation records what was used."""
    value = None
    if field == "example":
        manifest = product.get("selectionManifest")
        if isinstance(manifest, dict):
            value = manifest.get("reason")
    elif field == "brief":
        expression = product.get("expressionBrief")
        if isinstance(expression, dict):
            value = expression.get("direction")
    elif field == "manualCriterion":
        plan = product.get("acceptancePlan")
        if isinstance(plan, list):
            manual = [
                item.get("criterion") for item in plan
                if isinstance(item, dict) and "passed" in item and item["passed"] is None
            ]
            if len(manual) == 1:
                value = manual[0]
    if not isinstance(value, str):
        fail("原试编译记录缺少可确认的基线，无法恢复该字段")
    return value


def same_actor(left, right):
    from .rsi_evaluation import canonical
    return canonical(left) == canonical(right)


def verify_source(db, account, proposal, generation, classification=None):
    source = proposal.get("source", {})
    report, basis = Feedback.current_work_report(
        db, account, proposal["reportId"], proposal["publicationId"], generation,
        source.get("reportInputManifestSha256"),
    )
    if source:
        pub = Feedback.publication(db, account, proposal["publicationId"])
        if (source["reportId"] != proposal["reportId"] or source["publicationId"] != proposal["publicationId"]
                or any(source[k] != pub[k] for k in ("versionId", "workId", "actualBodySha256", "workLink"))
                or source.get("observationBasis", basis) != basis):
            fail("原作品、交付版本或报告来源与提案不符")
    if classification == "measured" and (basis != "observed" or source.get("question", {}).get("source") == "simulation"):
        fail("演练来源仅可用于合成演练，不能形成实测比较")
    return report, basis


def graded_entries(db, eid):
    entries = []
    for record in db.execute(
        "SELECT p.id,p.body,g.body AS grade FROM improvement_packet p JOIN improvement_grade g ON g.packet=p.id "
        "WHERE p.experiment=? ORDER BY p.rowid", (str(eid),),
    ):
        packet, grade = json.loads(record["body"]), json.loads(record["grade"])
        if (grade["packetId"] != record["id"] or packet["packetId"] != record["id"]
                or sha256(packet["draft"].encode()).hexdigest() != packet["artifactSha256"]):
            fail("盲包与评分引用或原稿摘要不符")
        entries.append({**grade, **{k: packet[k] for k in
                        ("arm", "unit", "repeat", "cohort", "artifactSha256", "materialSha256")}})
    return entries


def evaluate_grades(body, entries):
    state, reason, metrics_by_arm = compare(
        body["standard"], entries, body["budgetFen"]
    )
    reference = {
        (r["blind_id"], r["repeat"]): r for r in body["referenceBaseline"]
    }
    if state == "passed":
        for entry in entries:
            if entry["arm"] != "baseline":
                continue
            prior = reference[(entry["unit"], entry["repeat"])]
            cost_key = (
                "cost_synthetic_fen"
                if body["classification"] == "synthetic"
                else "cost_fen"
            )
            expected = [
                prior.get(key)
                for key in (
                    "first_pass",
                    "adopted_after_review",
                    "edit_minutes",
                    cost_key,
                    "hard_fact_errors",
                    "rights_errors",
                )
            ]
            observed = [
                entry[key]
                for key in (
                    "firstPass",
                    "adopted",
                    "minutes",
                    "costFen",
                    "factErrors",
                    "rightsErrors",
                )
            ]
            if observed != expected:
                state, reason = (
                    "insufficient",
                    "基线盲评与冻结的原始逐件观测不一致",
                )
                break
    return state, reason, metrics_by_arm


def verify_decision(db, account, experiment, proposal, verdict, generation):
    """Admission uses the exact original evidence, including the votes and assigned reviewer."""
    verify_source(db, account, proposal, generation, experiment["classification"])
    standard = experiment["standard"]
    recorded = db.execute("SELECT digest FROM improvement_standard WHERE account=? AND version=?",
                          (account, standard["version"])).fetchone()
    if (not recorded or recorded[0] != checksum(standard)
            or recorded[0] != experiment["standardSha256"]
            or any(experiment[key] != verdict[key] for key in (
                "accountId", "proposalId", "experimentId", "standardSha256", "setupSha256", "classification",
                "target", "budgetFen", "stopCondition"))
            or any(proposal[key] != experiment[key] for key in (
                "accountId", "proposalId", "target", "budgetFen", "stopCondition", "source"))
            or account != verdict["accountId"]
            or verdict["sourceReportId"] != proposal["reportId"]
            or verdict["sourceReportManifestSha256"] != proposal["source"]["reportInputManifestSha256"]):
        fail("试验与原提案、冻结标准或来源报告不符")
    entries = graded_entries(db, experiment["experimentId"])
    if (checksum(entries) != verdict["gradesSha256"] or len(entries) != verdict["gradeCount"]
            or same_actor(verdict["actor"], proposal["author"])
            or any(same_actor(entry["reviewer"], proposal["author"]) for entry in entries)):
        fail("独立裁决与原评分记录不一致")
    state, _, metrics_by_arm = evaluate_grades(experiment, entries)
    if state != verdict["state"] or metrics_by_arm != verdict["metrics"]:
        fail("独立评分复算与原裁决不一致")


class ImprovementStore:
    def __init__(self, directory):
        self.directory = directory
        self.feedback = Feedback(directory)
        self.packages = AccountPackages(directory)

    @contextmanager
    def db(self):
        with self.feedback.db() as db:
            for ddl in (
                "CREATE TABLE IF NOT EXISTS improvement_proposal(id TEXT PRIMARY KEY,account TEXT,key TEXT,signature TEXT,body TEXT,UNIQUE(account,key))",
                "CREATE TABLE IF NOT EXISTS improvement_standard(account TEXT,version TEXT,digest TEXT,PRIMARY KEY(account,version))",
                "CREATE TABLE IF NOT EXISTS improvement_experiment(id TEXT PRIMARY KEY,account TEXT,key TEXT,proposal TEXT REFERENCES improvement_proposal,signature TEXT,body TEXT,decision TEXT,UNIQUE(account,key))",
                "CREATE TABLE IF NOT EXISTS improvement_packet(id TEXT PRIMARY KEY,experiment TEXT REFERENCES improvement_experiment,body TEXT)",
                "CREATE INDEX IF NOT EXISTS packets_in_experiment ON improvement_packet(experiment)",
                "CREATE TABLE IF NOT EXISTS improvement_grade(packet TEXT PRIMARY KEY REFERENCES improvement_packet,body TEXT)",
            ):
                db.execute(ddl)
            yield db

    @staticmethod
    def owned(db, table, account, key):
        row = db.execute(
            f"SELECT * FROM {table} WHERE account=? AND id=?", (str(account), str(key))
        ).fetchone()
        if not row:
            raise HTTPException(404, "当前账号没有此记录")
        return row

    def current_learning(self, account, proposal):
        """A case may justify a comparison only while that exact source is still admitted."""
        if not proposal.get("memoryId"):
            if proposal.get("memoryRevision") or proposal["trigger"] == "single-observation":
                invalid("请指定本号经验及其修订")
            return
        from . import node_memory
        from .node_context import NodeContext
        with NodeContext(self.directory).db() as db:
            item = node_memory.one(db, account, proposal["memoryId"])
            ref = item.get("feedbackRef", {})
            if not ref or ref.get("publicationId") != proposal["publicationId"] or ref.get("reportId") != proposal["reportId"]:
                fail("经验与报告或作品不一致，请核对来源")
            node_memory.read(db, account, {"key": item["id"], "version": proposal["memoryRevision"]}, "evaluation")
            if proposal["trigger"] != "single-observation" and (
                proposal["trigger"] != "edits" or len(ref["reviewIds"]) < 2
            ):
                fail("单篇观察仅作假设，反复改稿需要多条具名返工依据")

    def propose(self, account, req):
        with self.db() as db:
            fields = req.model_dump(mode="json")
            for field in ("memoryId", "memoryRevision"):
                if fields[field] is None:
                    fields.pop(field)
            signature = checksum(fields)
            old = db.execute(
                "SELECT * FROM improvement_proposal WHERE account=? AND key=?",
                (account, req.proposalKey),
            ).fetchone()
            if old:
                if old["signature"] != signature:
                    fail("提案编号已用于不同内容")
                return json.loads(old["body"])
            report, basis = verify_source(db, account, fields, self.directory.get(account)["bindingGeneration"])
            self.current_learning(account, fields)
            pub = self.feedback.publication(db, account, req.publicationId)
            if not pub.get("workId"):
                fail("原发布操作未关联创意工作，无法从此快照提出试用")
            if req.trigger == "single-exposure" and report["inputManifest"][
                "definition"
            ]["metric"] not in ("views", "impressions"):
                invalid("一次曝光假设需要对应的曝光或浏览记录")
            if not any(
                i["publicationId"] == str(req.publicationId)
                for i in report["inputManifest"]["inputs"]
            ):
                fail("所选作品不在来源报告的冻结输入中")
            source = {
                "publicationId": str(req.publicationId),
                "workId": pub["workId"],
                "versionId": pub["versionId"],
                "reportId": str(req.reportId),
                "reportInputManifestSha256": report["inputManifestSha256"],
                "observationBasis": basis,
                "workLink": pub["workLink"],
                "actualBodySha256": pub["actualBodySha256"],
            }
            if req.questionId:
                q = db.execute(
                    "SELECT body FROM feedback_question WHERE id=? AND account=? AND publication=?",
                    (str(req.questionId), account, str(req.publicationId)),
                ).fetchone()
                if not q:
                    fail("读者问题与所选账号作品不同")
                source["question"] = json.loads(q[0])
            creative = self.feedback.deliveries.creatives.row(db, pub["versionId"])
            history = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM creative_version WHERE work=? AND account=? ORDER BY number",
                    (pub["workId"], account),
                )
            ]
            source["sourceVersionHistory"] = history
            if req.targetType == "package":
                if req.field not in FIELDS:
                    invalid("请选择已登记的账号包字段")
                pack = self.packages.pin(account)
                target = {
                    "type": "package",
                    "baseVersion": pack["version"],
                    "baselineValue": pack["fields"][req.field],
                }
            else:
                if (
                    req.field not in ("brief", "example", "manualCriterion")
                    or len(req.candidateValue) > 500
                ):
                    invalid("该制作字段不支持本次比较")
                source_run = json.loads(creative["body"]).get("sourceRun")
                if not isinstance(source_run, dict) or not source_run.get("compileId"):
                    fail("原作品缺少方法编译记录，请改用账号包提案")
                compile = read_compilation(
                    self.directory, account, source_run["compileId"]
                )
                version = compile["definitionVersion"]
                skill = compile["skill"]
                with self.directory.db() as catalog:
                    row = (
                        catalog.execute(
                            "SELECT body FROM method_rule WHERE account=? AND skill=? AND version=?",
                            (account, skill, version),
                        ).fetchone()
                        if version
                        else None
                    )
                if version and not row:
                    fail("原制作方法版本缺失")
                target = {
                    "type": "method",
                    "baseVersion": version,
                    "skill": skill,
                    "baselineValue": json.loads(row[0])[req.field]
                    if row else compiled_baseline(compile, req.field),
                }
            if target["baselineValue"] == req.candidateValue:
                invalid("候选字段与基线相同")
            pid = str(uuid4())
            body = {
                **fields,
                "proposalId": pid,
                "source": source,
                "target": {
                    **target,
                    "accountId": account,
                    "field": req.field,
                    "candidateValue": req.candidateValue,
                },
                "status": "hypothesis"
                if req.trigger in ("single-exposure", "single-observation")
                else "proposed",
                "createdAt": now(),
            }
            db.execute(
                "INSERT INTO improvement_proposal VALUES(?,?,?,?,?)",
                (pid, account, req.proposalKey, signature, encoded(body)),
            )
            return body

    def freeze(self, account, req):
        standard, units, base = freeze_inputs(req)
        sign = checksum(req.model_dump(mode="json"))
        fingerprint = checksum(standard)
        with self.db() as db:
            prop = json.loads(
                self.owned(db, "improvement_proposal", account, req.proposalId)["body"]
            )
            if prop["status"] == "hypothesis":
                fail("一次曝光仅作假设，不能直接进入方法放行")
            prior = db.execute(
                "SELECT * FROM improvement_experiment WHERE account=? AND key=?",
                (account, req.experimentKey),
            ).fetchone()
            if prior:
                if prior["signature"] != sign:
                    fail("试验已冻结，修改标准、材料或候选须建立新试验")
                return self.view(db, prior)
            verify_source(db, account, prop, self.directory.get(account)["bindingGeneration"], req.classification)
            self.current_learning(account, prop)
            old = db.execute(
                "SELECT digest FROM improvement_standard WHERE account=? AND version=?",
                (account, req.standardVersion),
            ).fetchone()
            if old and old[0] != fingerprint:
                fail("同名标准已冻结，修改后须使用新版本和新试验")
            db.execute(
                "INSERT OR IGNORE INTO improvement_standard VALUES(?,?,?)",
                (account, req.standardVersion, fingerprint),
            )
            eid = str(uuid4())
            body = {
                "experimentId": eid,
                "proposalId": prop["proposalId"],
                "experimentKey": req.experimentKey,
                "accountId": account,
                "classification": req.classification,
                "standard": standard,
                "standardSha256": fingerprint,
                "setupSha256": sign,
                "model": req.baselineModel,
                "conditions": req.baselineConditions,
                "createdAt": now(),
                "fileSha256": {
                    name: getattr(req, name).sha256
                    for name in ("contract", "allocation", "packets", "baselineScores")
                },
                "referenceBaseline": base,
                "target": prop["target"],
                "source": prop["source"],
                "budgetFen": prop["budgetFen"],
                "stopCondition": prop["stopCondition"],
            }
            db.execute(
                "INSERT INTO improvement_experiment VALUES(?,?,?,?,?,?,NULL)",
                (
                    eid,
                    account,
                    req.experimentKey,
                    prop["proposalId"],
                    sign,
                    encoded(body),
                ),
            )
            packets = []
            for u in units:
                for repeat in range(1, standard["repeats"] + 1):
                    for arm in ("baseline", "candidate"):
                        text = u[arm]
                        bid = str(uuid4())
                        pkt = {
                            k: u[k]
                            for k in (
                                "unit",
                                "task",
                                "cohort",
                                "brief",
                                "material",
                                "materialSha256",
                            )
                        }
                        pkt.update(
                            packetId=bid,
                            arm=arm,
                            repeat=repeat,
                            draft=text,
                            artifactSha256=sha256(text.encode()).hexdigest(),
                        )
                        packets.append((bid, eid, encoded(pkt)))
            secrets.SystemRandom().shuffle(packets)
            db.executemany("INSERT INTO improvement_packet VALUES(?,?,?)", packets)
            return self.view(db, self.owned(db, "improvement_experiment", account, eid))

    def view(self, db, row):
        body = json.loads(row["body"])
        body.pop("referenceBaseline", None)
        packets = []
        decision = json.loads(row["decision"]) if row["decision"] else None
        for r in db.execute(
            "SELECT p.body,g.body AS grade FROM improvement_packet p LEFT JOIN improvement_grade g ON g.packet=p.id WHERE p.experiment=? ORDER BY p.rowid",
            (row["id"],),
        ):
            p = json.loads(r["body"])
            if not decision:
                p.pop("arm")
            p["grade"] = json.loads(r["grade"]) if r["grade"] else None
            packets.append(p)
        return {**body, "packets": packets, "decision": decision}

    def score(self, account, eid, req):
        with self.db() as db:
            row = self.owned(db, "improvement_experiment", account, eid)
            body = json.loads(row["body"])
            if req.standardSha256 != body["standardSha256"]:
                fail("评分引用的标准摘要已不符")
            prop = json.loads(
                self.owned(db, "improvement_proposal", account, row["proposal"])["body"]
            )
            if same_actor(req.reviewer, prop["author"]):
                fail("提案执行者不能给自己的比较提交独立评分")
            checked = False
            for grade in req.grades:
                packet = db.execute(
                    "SELECT id FROM improvement_packet WHERE id=? AND experiment=?",
                    (str(grade.packetId), str(eid)),
                ).fetchone()
                if not packet:
                    fail("盲包不属于本次试验，不能沿用其他试验的评分")
                record = {
                    **grade.model_dump(mode="json"),
                    "reviewer": req.reviewer,
                    "evidence": req.evidence,
                }
                previous = db.execute(
                    "SELECT body FROM improvement_grade WHERE packet=?",
                    (str(grade.packetId),),
                ).fetchone()
                if previous:
                    if json.loads(previous[0]) != record:
                        fail("已递交盲评不能覆盖")
                    continue
                if row["decision"]:
                    fail("裁决已冻结，不再接收新评分")
                if not checked:
                    verify_source(db, account, prop, self.directory.get(account)["bindingGeneration"], body["classification"])
                    self.current_learning(account, prop)
                    checked = True
                db.execute(
                    "INSERT INTO improvement_grade VALUES(?,?)",
                    (str(grade.packetId), encoded(record)),
                )
            return self.view(db, row)

    def decide(self, account, eid, req):
        with self.db() as db:
            row = self.owned(db, "improvement_experiment", account, eid)
            body = json.loads(row["body"])
            if body["standardSha256"] != req.standardSha256:
                fail("裁决必须使用本试验的原标准")
            if row["decision"]:
                return json.loads(row["decision"])
            prop = json.loads(
                self.owned(db, "improvement_proposal", account, row["proposal"])["body"]
            )
            verify_source(db, account, prop, self.directory.get(account)["bindingGeneration"], body["classification"])
            self.current_learning(account, prop)
            if same_actor(req.actor, prop["author"]):
                fail("提案执行者不能代替独立评价人作出裁决")
            entries = graded_entries(db, eid)
            if any(same_actor(entry["reviewer"], prop["author"]) for entry in entries):
                fail("评分与提案执行者未分离，请核对冻结记录")
            state, reason, metrics_by_arm = evaluate_grades(body, entries)
            verdict = {
                "decisionId": str(uuid4()),
                "experimentId": str(eid),
                "proposalId": prop["proposalId"],
                "accountId": account,
                "classification": body["classification"],
                "state": state,
                "reason": reason,
                "standardSha256": body["standardSha256"],
                "setupSha256": body["setupSha256"],
                "gradesSha256": checksum(entries),
                "gradeCount": len(entries),
                "sourceReportId": prop["source"]["reportId"],
                "sourceReportManifestSha256": prop["source"][
                    "reportInputManifestSha256"
                ],
                "target": prop["target"],
                "budgetFen": prop["budgetFen"],
                "stopCondition": prop["stopCondition"],
                "eligibleForLocalTrial": state == "passed",
                "commercialEvidence": False,
                "metrics": metrics_by_arm,
                "actor": req.actor,
                "createdAt": now(),
            }
            db.execute(
                "UPDATE improvement_experiment SET decision=? WHERE id=?",
                (encoded(verdict), str(eid)),
            )
            return verdict

    @contextmanager
    def admission(self, account, experiment_id):
        """Keep the observation ledger stable until the package pointer is committed."""
        with self.db() as db:
            row = self.owned(db, "improvement_experiment", account, experiment_id)
            if not row["decision"]:
                fail("试验尚未独立裁决")
            prop = self.owned(db, "improvement_proposal", account, row["proposal"])
            proposal = json.loads(prop["body"])
            self.current_learning(account, proposal)
            verdict = json.loads(row["decision"])
            generation = self.directory.get(account)["bindingGeneration"]
            experiment = json.loads(row["body"])
            if (experiment["experimentId"] != row["id"] or experiment["proposalId"] != row["proposal"]
                    or experiment["setupSha256"] != row["signature"]):
                fail("试验编号、原提案或冻结条件不一致")
            verify_decision(db, account, experiment, proposal, verdict, generation)
            if proposal.get("memoryId"):
                verdict["learningRef"] = {"key":proposal["memoryId"],"version":proposal["memoryRevision"]}
            yield verdict, generation

    def decision(self, account, experiment_id):
        with self.admission(account, experiment_id) as (verdict, _):
            return verdict

    def proposal_view(self, db, account, raw, generation):
        proposal = json.loads(raw)
        try:
            verify_source(db, account, proposal, generation)
            self.current_learning(account, proposal)
        except HTTPException as exc:
            proposal["evidenceIssue"] = exc.detail
        return proposal

    def overview(self, account):
        generation = self.directory.get(account)["bindingGeneration"]
        with self.db() as db:
            return {
                "accountId": account,
                "proposals": [
                    self.proposal_view(db, account, r[0], generation)
                    for r in db.execute(
                        "SELECT body FROM improvement_proposal WHERE account=? ORDER BY rowid DESC",
                        (account,),
                    )
                ],
                "experiments": [
                    {
                        **{
                            k: json.loads(r["body"])[k]
                            for k in (
                                "experimentId",
                                "proposalId",
                                "experimentKey",
                                "standardSha256",
                                "classification",
                            )
                        },
                        "decision": json.loads(r["decision"])
                        if r["decision"]
                        else None,
                    }
                    for r in db.execute(
                        "SELECT body,decision FROM improvement_experiment WHERE account=? ORDER BY rowid DESC",
                        (account,),
                    )
                ],
            }


def routes(directory):
    store = ImprovementStore(directory)
    router = APIRouter(prefix="/api/improvements")

    def owner(req, expected=None):
        account = selected_account(directory, req)
        if not account or expected and account != str(expected):
            raise HTTPException(403, "请切换至对应经营账号")
        return account

    @router.get("")
    def listing(request: Request):
        return store.overview(owner(request))

    @router.post("/proposals")
    def propose(req: Proposal, request: Request):
        return store.propose(owner(request, req.accountId), req)

    @router.post("/experiments")
    def freeze(req: Freeze, request: Request):
        return store.freeze(owner(request, req.accountId), req)

    @router.get("/experiments/{eid}")
    def experiment(eid: UUID, request: Request):
        a = owner(request)
        with store.db() as db:
            return store.view(db, store.owned(db, "improvement_experiment", a, eid))

    @router.get("/experiments/{eid}/blind-packets")
    def blind_packets(eid: UUID, request: Request):
        account = owner(request)
        with store.db() as db:
            trial = store.view(
                db, store.owned(db, "improvement_experiment", account, eid)
            )
            packets = [
                {
                    k: p[k]
                    for k in (
                        "packetId",
                        "unit",
                        "repeat",
                        "brief",
                        "draft",
                        "materialSha256",
                        "artifactSha256",
                    )
                }
                for p in trial["packets"]
            ]
            return JSONResponse(
                {
                    "experimentId": str(eid),
                    "standardSha256": trial["standardSha256"],
                    "criterion": trial["standard"]["criterion"],
                    "classification": trial["classification"],
                    "packets": packets,
                },
                headers={
                    "Cache-Control": "no-store",
                    "Content-Disposition": f'attachment; filename="blind-{eid}.json"',
                },
            )

    @router.post("/experiments/{eid}/scores")
    def score(eid: UUID, req: Grades, request: Request):
        return store.score(owner(request, req.accountId), eid, req)

    @router.post("/experiments/{eid}/decision")
    def decide(eid: UUID, req: Decide, request: Request):
        return store.decide(owner(request, req.accountId), eid, req)

    @router.get("/experiments/{eid}/decision")
    def decision(eid: UUID, request: Request):
        return store.decision(owner(request), eid)

    return router
