"""Account-scoped release decisions backed by an independently frozen verdict."""

from contextlib import closing, nullcontext
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from uuid import uuid4

from fastapi import HTTPException

from .account_packages import AccountPackages

# Delivery limits, authorizations and factual claims require their own source of authority.
LOCAL_FIELDS = {"rules", "examples", "counterexamples", "preferences"}


def report(db, account):
    return [
        json.loads(row[0])
        for row in db.execute(
            "SELECT body FROM package_release WHERE account=? ORDER BY rowid DESC",
            (account,),
        )
    ]


def verify_trial_evidence(db, account, release):
    """Use the approval's exact experiment even for releases created before source pins."""
    from .feedback_learning import signals
    from .improvement_trials import verify_decision
    from . import node_memory
    with signals(db) as ledger:
        frozen = ledger.execute("""SELECT p.body,e.body AS experiment,e.decision,e.signature,e.proposal FROM improvement_experiment e
            JOIN improvement_proposal p ON p.id=e.proposal AND p.account=e.account
            WHERE e.account=? AND e.id=?""",(account,release["experimentId"])).fetchone()
        if not frozen or not frozen["decision"]:
            raise HTTPException(409, "试用的独立裁决缺失")
        verdict = json.loads(frozen["decision"])
        proposal = json.loads(frozen["body"])
        experiment = json.loads(frozen["experiment"])
        if experiment["setupSha256"] != frozen["signature"] or proposal["proposalId"] != frozen["proposal"]:
            raise HTTPException(409, "试用与冻结条件或原提案不符")
        verify_decision(ledger, account, experiment, proposal, verdict, node_memory.generation(db, account))
        if (verdict["state"] != "passed" or not verdict["eligibleForLocalTrial"]
                or any(verdict[key] != release[key] for key in (
                    "accountId", "experimentId", "decisionId", "standardSha256", "classification",
                    "target", "budgetFen", "stopCondition"))):
            raise HTTPException(409, "试用与原裁决不符")
    if not proposal.get("memoryId"):
        if release.get("learningRef"):
            raise HTTPException(409,"试用的短期经验引用缺失")
        return
    pin = {"key":proposal["memoryId"],"version":proposal["memoryRevision"]}
    if release.get("learningRef",pin) != pin:
        raise HTTPException(409,"试用的短期经验版本不符")
    item = node_memory.one(db,account,pin["key"])
    source = item.get("feedbackRef",{})
    if (source.get("publicationId") != proposal["publicationId"] or source.get("reportId") != proposal["reportId"]):
        raise HTTPException(409,"试用经验的来源已变化")
    node_memory.read(db,account,pin,"evaluation")


def verify_package_field(db, account, version, field):
    row = db.execute("""SELECT body FROM directory.package_release WHERE account=?
                      AND json_extract(body,'$.candidateVersion')=? AND json_extract(body,'$.target.field')=?""",
                     (account,version,field)).fetchone()
    if row:
        try:
            verify_trial_evidence(db,account,json.loads(row[0]))
        except HTTPException as exc:
            raise HTTPException(409,f"账号包试用依据不可用，{exc.detail}。请核对原试验或回退") from exc


def replay(db, account, key, signature):
    previous = db.execute("SELECT owner,digest,result FROM package_command WHERE id=?", (key,)).fetchone()
    if previous:
        if previous["owner"] != account or previous["digest"] != signature:
            raise HTTPException(409, "命令标识已用于其他内容")
        return json.loads(previous["result"])


def current(db, account):
    return next((entry for entry in report(db, account)
                 if entry["state"] in {"active", "paused"}), None)


def conflict(head, body, expected, releases):
    return HTTPException(409, {
        "message": "账号包生效指针已变化，请比较后重新决定",
        "expectedRevision": expected,
        "revision": head["revision"],
        "active": head["active"],
        "activeFields": body["fields"],
        "releases": releases,
    })


class PackageReleases:
    def __init__(self, directory):
        self.packages = AccountPackages(directory)

    def inspect(self, account):
        with self.packages.db() as db:
            head = self.packages.head(db, account)
            response = {"accountId": account, "revision": head["revision"], "active": head["active"],
                        "fields": self.packages.version(db, account, head["active"])["fields"],
                        "releases": report(db, account)}
        reserved = self.reservations(account) if response["releases"] else {}
        for release in response["releases"]:
            if release["state"] in {"active","paused"}:
                from .node_context import NodeContext
                with NodeContext(self.packages.directory).db() as context:
                    try:
                        verify_trial_evidence(context,account,release)
                    except HTTPException as exc:
                        release["evidenceIssue"] = exc.detail
            release["reservedFen"] = reserved.get(release["releaseId"], 0)
            release["budgetReached"] = release["reservedFen"] >= release["budgetFen"]
        return response

    def reservations(self, account):
        path = self.packages.directory.root / "signals.sqlite3"
        if not path.is_file():
            return {}
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='work_run_release'").fetchone():
                return {}
            return dict(db.execute(
                """SELECT p.release,SUM(p.reserved) FROM work_run_release p
                   JOIN work_run r ON r.id=p.run WHERE r.account=? GROUP BY p.release""",
                (account,),
            ))

    def write(self, account, data):
        key = data["commandId"]
        signature = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        if data["action"] == "approve":
            # A replay retrieves its original receipt even if the source was withdrawn later.
            with self.packages.db() as db:
                prior = replay(db, account, key, signature)
                if prior:
                    return prior
            if not data["experimentId"]:
                raise HTTPException(422, "请选择独立裁决")
            from .improvement_trials import ImprovementStore

            admission = ImprovementStore(self.packages.directory).admission(account, data["experimentId"])
        else:
            admission = nullcontext((None, None))
        with admission as (verdict, generation), self.packages.db() as db:
            prior = replay(db, account, key, signature)
            if prior:
                return prior
            head = self.packages.head(db, account)
            active = self.packages.version(db, account, head["active"])
            releases = report(db, account)
            if data["revision"] != head["revision"]:
                raise conflict(head, active, data["revision"], releases)
            action = data["action"]
            if action == "approve":
                if self.packages.directory._row(db, account)["generation"] != generation:
                    raise HTTPException(409, "试用审批期间绑定已变化，请重新核对")
                if verdict["state"] != "passed" or not verdict["eligibleForLocalTrial"]:
                    raise HTTPException(409, "仅通过独立裁决的候选可以试用")
                target = verdict["target"]
                if target["accountId"] != account:
                    raise HTTPException(403, "裁决不属于当前经营账号")
                if any(entry["decisionId"] == verdict["decisionId"] for entry in releases):
                    raise HTTPException(409, "此裁决已有试用决定")
                release = {"releaseId": str(uuid4()), "accountId": account,
                           "experimentId": verdict["experimentId"], "decisionId": verdict["decisionId"],
                           "target": target, "budgetFen": verdict["budgetFen"],
                           "classification": verdict["classification"],
                           "standardSha256": verdict["standardSha256"],
                           "stopCondition": verdict["stopCondition"], "candidateVersion": None,
                           "baselineVersion": head["active"], "state": "authority_required",
                           "events": []}
                if verdict.get("learningRef"):
                    release["learningRef"] = verdict["learningRef"]
                if target["type"] == "package" and target["field"] in LOCAL_FIELDS:
                    field = target["field"]
                    if current(db, account):
                        raise HTTPException(409, "请先结束当前限域试用")
                    if (target["baseVersion"] != head["active"] or
                            target["baselineValue"] != active["fields"][field]):
                        raise conflict(head, active, data["revision"], releases)
                    version = self.packages.append(
                        db, account, head["active"],
                        {**active["fields"], field: target["candidateValue"]},
                    )
                    db.execute("UPDATE package_head SET active=? WHERE account=?", (version, account))
                    release.update(candidateVersion=version, state="active")
                else:
                    db.execute("UPDATE package_head SET revision=revision+1 WHERE account=?", (account,))
            else:
                release = next((entry for entry in releases if entry["releaseId"] == data["releaseId"]), None)
                if not release:
                    raise HTTPException(404, "当前账号没有此试用")
                if release["state"] not in {"active", "paused"} or head["active"] != release["candidateVersion"]:
                    raise HTTPException(409, "该试用已结束或指针已变化")
                if not data["evidence"].strip():
                    raise HTTPException(422, "请填写停止或回退依据")
                if action == "pause":
                    if release["state"] != "active":
                        raise HTTPException(409, "试用已经暂停")
                    release["state"] = "paused"
                    db.execute("UPDATE package_head SET revision=revision+1 WHERE account=?", (account,))
                else:
                    baseline = self.packages.version(db, account, release["baselineVersion"])
                    self.packages.check_examples(db, account, baseline["styleReferences"])
                    db.execute("UPDATE package_head SET active=?,revision=revision+1 WHERE account=?",
                               (release["baselineVersion"], account))
                    release["state"] = "rolled_back"
            release["events"].append({"action": action, "actor": data["actor"].strip(),
                                      "evidence": data["evidence"].strip(), "revision": head["revision"] + 1,
                                      "createdAt": datetime.now(timezone.utc).isoformat()})
            db.execute("INSERT INTO package_release VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                       (release["releaseId"], account, json.dumps(release, ensure_ascii=False)))
            result = {"release": release, "revision": head["revision"] + 1}
            db.execute("INSERT INTO package_command VALUES(?,?,?,?)",
                       (key, account, signature, json.dumps(result, ensure_ascii=False)))
            return result
