"""Plan changes and admission facts in the work ledger transaction."""

import json
from hashlib import sha256

from fastapi import HTTPException

from . import marketing_signals


def conflict(message):
    raise HTTPException(409, message)


def baseline(db, work):
    brief = marketing_signals.work_brief(db, work)
    if not brief:
        return None
    # Keep a comparison key per field. A revocation must not leave copied material in events.
    return {
        "campaign": brief["campaign"],
        "version": brief["brief_version"],
        "fields": {
            field: sha256(json.dumps(brief.get(field), sort_keys=True).encode()).hexdigest()
            for field in ("goal", "success", "audience", "facts", "deliverables", "deadline", "budget_cents")
        },
    }


def changes(db, run):
    row = db.execute("SELECT detail FROM work_run_event WHERE run=? AND kind='admitted' LIMIT 1",
                     (run["id"],)).fetchone()
    previous = json.loads(row[0]).get("brief") if row else None
    if not previous:
        return None
    current = baseline(db, run["work"])
    if not current or current["campaign"] != previous["campaign"]:
        return {"changed": ["活动归属"], "blocking": True}
    changed = [k for k, v in previous["fields"].items() if current["fields"].get(k) != v]
    return {"campaign": previous["campaign"], "original": previous["version"], "current": current["version"],
            "changed": changed, "blocking": bool(changed)}


def control(db, rid):
    row = db.execute("""SELECT id,detail FROM work_run_event WHERE run=? AND kind IN ('paused','resumed')
                        ORDER BY id DESC LIMIT 1""", (rid,)).fetchone()
    return {"epoch": row[0], **json.loads(row[1])} if row else {"epoch": 0}


def fees(db, work):
    """A previous run still consumes this work's reservation."""
    actual = reserved = unknown = 0
    for item in db.execute(
        """SELECT q.state,q.fee_status,q.fee_cents,l.ceiling,a.mode FROM work_run p
           JOIN work_run_attempt a ON a.run=p.id JOIN work_run_request q ON q.attempt=a.id
           LEFT JOIN work_run_fee_limit l ON l.request=q.id WHERE p.work=?""", (work,),
    ):
        actual += item["fee_cents"] or 0
        if item["mode"] != "dsh" or (item["fee_status"] == "not_submitted" and item["state"] in {"failed", "stopped"}):
            continue
        if item["fee_status"] in ("unknown", "pending", "unreported") or item["fee_cents"] is None:
            if item["ceiling"] is None:
                unknown += 1
            else:
                reserved += item["ceiling"]
    return {"actual": actual, "reserved": reserved, "unbounded": unknown}


def check_budget(db, run, budget, maximum):
    amounts = fees(db, run["work"])
    if budget > maximum or budget < amounts["actual"] + amounts["reserved"]:
        conflict("预算须覆盖本工作实际费用与未核账预留，且不得超过资源预留")
    if amounts["unbounded"] and budget < run["budget"]:
        conflict("原请求尚无可核实的费用上限，请先核账再下调预算")


def graph(db, rid):
    return {n["key"]: {"label": n["label"], "kind": n["kind"], "dependsOn": json.loads(n["dependencies"]),
                       "artifactId": n["artifact"], "generation": n["generation"], "state": n["state"]}
            for n in db.execute("SELECT * FROM work_run_node WHERE run=? ORDER BY rowid", (rid,))}


def impact(nodes, target, deps):
    """Find the original consumers before replacing one set of incoming edges."""
    affected = [target]
    seen = {target}
    for key in affected:
        for child, info in nodes.items():
            if child not in seen and key in info["dependsOn"]:
                seen.add(child)
                affected.append(child)
    for dep in deps:
        if dep not in nodes:
            conflict("计划依赖节点不存在：" + dep)
        if dep in seen:
            conflict("修改会形成循环依赖：" + dep)
    return affected


def reset(db, rid, keys):
    for key in keys:
        db.execute("""UPDATE work_run_attempt SET state='withdrawn_before_dispatch' WHERE id IN
                      (SELECT attempt FROM work_run_node WHERE run=? AND key=? AND state='claimed')""",
                   (rid, key))
        db.execute("""UPDATE work_run_node SET state='pending',attempt=NULL,actor=NULL,artifact=NULL,
                      generation=generation+1,changes=NULL,minutes=0 WHERE run=? AND key=?""", (rid, key))


def verify_artifacts(db, rid, nodes):
    for key, node in nodes.items():
        if node["state"] != "adopted":
            continue
        row = db.execute("SELECT content,digest,attempt FROM work_run_artifact WHERE id=? AND run=? AND node=?",
                         (node["artifactId"], rid, key)).fetchone()
        if not row or sha256(row["content"]).hexdigest() != row["digest"]:
            conflict("已采用产物缺失或摘要不符，请先核查：" + key)
        if row["attempt"]:
            yield row["attempt"]


def resume_href(db, work, rid):
    if db.execute("""SELECT COUNT(*) FROM sqlite_master WHERE type='table'
                     AND name IN ('allocation_work','opportunity')""").fetchone()[0] != 2:
        return None
    row = db.execute("""SELECT o.signal FROM allocation_work w JOIN opportunity o ON o.id=w.opportunity
                        WHERE w.id=?""", (work,)).fetchone()
    return f"#/ideas/signal/{row[0]}/{work}/{rid}" if row and row[0] else None


def capacity(db, account, kind, *, current=None):
    """The request reservation and this check share the ledger's immediate transaction."""
    import os
    import time

    render = kind == "cover"
    key = "SUPERMARKETING_RUN_RENDER_SLOTS" if render else "SUPERMARKETING_RUN_MODEL_SLOTS"
    raw = os.environ.get(key)
    # CPU count bounds concurrent local renderers. Model concurrency may be set by the host.
    limit = (os.cpu_count() or 1) if render else None
    error = ""
    if raw is not None:
        try:
            limit = int(raw)
            if limit < 0:
                raise ValueError
        except ValueError:
            limit = 0
            error = "本机并发配置无效，请检查 " + key
    active = [] if db is None else db.execute(
        """SELECT p.account,p.work,p.id,q.id AS request,q.state
           FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
           JOIN work_run p ON p.id=a.run JOIN work_run_node n ON n.run=p.id AND n.key=a.node
           WHERE n.kind=? AND q.state IN ('dispatching','running','unknown','stop_requested')
           AND NOT (n.kind='cover' AND q.state='unknown' AND q.process_ended IS 1)
           AND q.id IS NOT ? AND (n.kind='cover' OR a.mode='dsh') ORDER BY q.rowid""",
        (kind, current),
    ).fetchall()
    if db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_run_queue'"
    ).fetchone():
        # A claimed but unsent ticket reserves exactly one slot. Once submitted,
        # its request above owns the slot regardless of the worker lease.
        active.extend(db.execute(
            """SELECT p.account,p.work,p.id,a.request,a.state
               FROM work_run_queue t JOIN work_run_attempt a ON a.id=t.attempt
               JOIN work_run p ON p.id=t.run JOIN work_run_node n ON n.run=t.run AND n.key=t.node
               WHERE t.resource=? AND n.attempt=a.id AND n.state='claimed'
               AND a.state='claimed' AND a.lease_until>? AND a.request IS NOT ?
               AND NOT EXISTS (SELECT 1 FROM work_run_request q WHERE q.attempt=a.id)""",
            (kind, time.time(), current)))
    if not error and limit is not None and len(active) >= limit:
        error = ("本机渲染" if render else "模型") + "并发额度已满，请先核查在途请求"
    # Only surface the current account's work links, even if another account holds the slot.
    return {"used": len(active), "limit": limit, "wait": error,
            "holders": [{"requestId": row["request"], "href": resume_href(db, row["work"], row["id"])}
                        for row in active if row["account"] == account]}


def check_capacity(db, account, kind, *, current=None):
    slot = capacity(db, account, kind, current=current)
    if slot["wait"]:
        conflict(slot["wait"])


def queue(db, run):
    work = db.execute("""SELECT w.deadline, w.state, a.day, a.minutes, a.cents FROM allocation_work w
                         LEFT JOIN allocation_reservation a ON a.work=w.id AND a.account=w.account
                         WHERE w.id=?""", (run["work"],)).fetchone()
    return {"deadline": work["deadline"], "allocationState": work["state"], "day": work["day"],
            "reviewMinutes": work["minutes"], "reservedCents": work["cents"],
            "resumeHref": resume_href(db, run["work"], run["id"]),
            "render": capacity(db, run["account"], "cover"), "model": capacity(db, run["account"], "copy")}


def effective_manifest(db, run):
    """Later evidence augments the run. Request identities still pin its original manifest."""
    row = db.execute("""SELECT json_extract(detail,'$.supplementManifestId') FROM work_run_event
                        WHERE run=? AND kind='plan_revised'
                        AND json_extract(detail,'$.supplementManifestId') IS NOT NULL
                        ORDER BY id DESC LIMIT 1""", (run["id"],)).fetchone()
    return row[0] if row else run["manifest"]


def require_supplement(before, after):
    if before["purpose"] != after["purpose"]:
        conflict("材料补充必须沿用原用途，改变用途请新建运行")
    old = {json.dumps(ref, sort_keys=True) for ref in before["references"]}
    new = {json.dumps(ref, sort_keys=True) for ref in after["references"]}
    additions = [json.loads(value) for value in new - old]
    if (old - new or not any(ref["kind"] in ("asset", "fragment") for ref in additions)
            or any(ref["kind"] not in ("asset", "fragment", "assessment") for ref in additions)):
        conflict("请保留原清单全部依据，仅追加授权素材或片段。更换主要输入请新建运行")
    return [{"kind": ref["kind"], "key": ref["key"], "version": ref["version"]}
            for ref in additions if ref["kind"] in ("asset", "fragment")]


def compilation_evidence(directory, account, compiled):
    """Check the saved compilation, source bytes and exact method without re-rendering."""
    from . import method_canvas, sku_library

    selected = compiled["selectionManifest"]
    recipe = compiled["mediaRecipe"]
    version = compiled["definitionVersion"]
    body = {k: v for k, v in compiled.items() if k != "compileId"}
    if (compiled["accountId"] != account or
            sha256(method_canvas.encode(body).encode()).hexdigest() != compiled["compileId"]):
        conflict("编译快照摘要或账号不符，请重新试编译")
    with directory.db() as db:
        stored = db.execute("SELECT png FROM method_compile WHERE id=? AND account=? AND skill=?",
                            (compiled["compileId"], account, compiled["skill"])).fetchone()
        if not stored or sha256(stored[0]).hexdigest() != recipe["sha256"]:
            conflict("首图试编译文件与原摘要不符，请重新试编译")
        rule = method_canvas.DEFAULT
        if version:
            row = db.execute("SELECT body FROM method_rule WHERE account=? AND skill=? AND version=?",
                             (account, compiled["skill"], version)).fetchone()
            if not row:
                conflict("缺少原方法版本，无法核对执行规则")
            rule = json.loads(row[0])
    with sku_library.connect(directory.root) as db:
        asset = sku_library.allow(db, selected["assetId"], "production", account)
        if asset["version"] != selected["assetVersion"] or asset["digest"] != selected["sourceSha256"]:
            conflict("主图版本或摘要已改变，请重新试编译")
        sku_library.verify_source_bytes(db, asset)
    return {"package": compiled["packageVersion"], "method": version, "skill": compiled["skill"],
            "assetId": asset["id"], "assetVersion": asset["version"], "sourceDigest": asset["digest"],
            "size": recipe["width"], "pixelBudget": recipe["pixelBudget"], "coverDigest": recipe["sha256"],
            "writingRule": sha256(method_canvas.encode({
                "definition": {k: v for k, v in rule.items() if k not in {"size", "budget"}},
                "expression": compiled["expressionBrief"], "input": compiled["inputName"],
                "selection": selected.get("reason"), "output": compiled["outputName"],
            }).encode()).hexdigest()}


def baseline_delta(directory, previous, original, candidate):
    from .account_packages import AccountPackages, EDITABLE_FIELDS

    common = []
    if previous["package"] != candidate["package"]:
        common.append(f"账号包 v{previous['package']} → v{candidate['package']}")
    if not original:
        common.append("原编译、主图或授权无法验证")
    else:
        if original["skill"] != candidate["skill"]:
            common.append("主技能已更换")
        if any(original[k] != candidate[k] for k in ("assetId", "assetVersion", "sourceDigest")):
            common.append("主图原件或版本已更换")
        if original["writingRule"] != candidate["writingRule"] and original["package"] == candidate["package"]:
            common.append("选材、表达或方法规则已改变")
    package_fields = []
    if original and original["package"] != candidate["package"]:
        packages = AccountPackages(directory)
        a, b = [packages.pin(previous["account"], item["package"]) for item in (original, candidate)]
        package_fields = [label for key, label in EDITABLE_FIELDS.items()
                          if a["fields"].get(key) != b["fields"].get(key)]
        if a["requirements"] != b["requirements"]:
            package_fields.append("交稿与审校标准")
        if a["styleReferences"] != b["styleReferences"]:
            package_fields.append("风格参考")
    cover = []
    if original:
        if original["size"] != candidate["size"]:
            cover.append(f"首图边长 {original['size']} → {candidate['size']} 像素")
        if original["pixelBudget"] != candidate["pixelBudget"]:
            cover.append("首图像素预算已改变")
        if original["coverDigest"] != candidate["coverDigest"]:
            cover.append("试编译首图内容已改变")
    return {"before": original, "after": candidate, "common": common, "cover": cover,
            "packageFields": package_fields, "previousCompileId": previous["compile"]}


def reuse_options(db, previous, compiled, before, after, release, delta):
    brief = changes(db, previous)
    options = []
    altered = not brief or set(brief["changed"]) - {"budget_cents", "deadline"}
    primary = compiled["selectionManifest"]
    for node in db.execute("""SELECT n.key,n.label,n.state,n.dependencies,n.artifact,a.digest,a.name
                              FROM work_run_node n LEFT JOIN work_run_artifact a ON n.artifact=a.id
                              WHERE n.run=? ORDER BY n.rowid""", (previous["id"],)):
        key = node["key"]
        problem = ""
        if node["state"] != "adopted":
            problem = "原步骤未采用产物"
        elif key not in {"body", "cover"} or json.loads(node["dependencies"]):
            problem = "原计划有额外步骤或依赖，请在新计划重新确认"
        elif not before or not before["ready"] or before["state"] == "历史":
            problem = "原清单或材料授权已失效"
        elif release:
            problem = "试用成果需要按新轮次重新制作"
        elif delta["common"]:
            problem = "、".join(delta["common"])
        elif key == "cover" and delta["cover"]:
            problem = "、".join(delta["cover"])
        elif before["purpose"] != after["purpose"]:
            problem = "使用范围已改变"
        elif key == "body" and altered:
            problem = "活动目标、受众、事实或交付要求已改变，正文需重审"
        elif key == "body" and (before["references"] != after["references"] or before["branch"] != after["branch"]):
            problem = "正文依赖的分支或清单已改变"
        elif key == "cover" and node["digest"] not in {primary["sourceSha256"], compiled["mediaRecipe"]["sha256"]}:
            if altered or before["references"] != after["references"] or before["branch"] != after["branch"]:
                problem = "封面含独立改动，请核对新要求后重新交接"
        if not problem and key == "body" and delta["cover"]:
            problem_free = "仅封面配方改变，正文材料与写作规则一致"
        else:
            problem_free = "主图与制作配方一致" if key == "cover" else "正文材料与写作规则一致"
        options.append({"node": key, "label": node["label"], "artifactId": node["artifact"],
                        "name": node["name"], "eligible": not problem,
                        "reason": problem or problem_free})
    return options


def origin(db, work):
    """Pin the actual match, skipping a later allocation that only carried this account."""
    for row in db.execute(
        """SELECT a.id,a.version,a.opportunity,a.run,d.id AS decision,d.detail,r.inputs
           FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
           JOIN match_run r ON r.id=a.run JOIN allocation_work w ON w.id=d.work AND w.account=d.account
           WHERE d.work=? ORDER BY a.version DESC""", (work,),
    ):
        decision = json.loads(row["detail"])
        if decision.get("carried_from"):
            continue
        inputs = json.loads(row["inputs"])
        source = db.execute("SELECT source FROM signal WHERE id=?", (inputs.get("signal"),)).fetchone()
        return {"source": source[0] if source else None, "opportunity": row["opportunity"], "signal": inputs.get("signal"),
                "signalRevision": inputs.get("signal_revision"), "decisionRevision": inputs.get("decisionRevision"),
                "match": row["run"], "allocation": row["id"], "allocationVersion": row["version"],
                "decision": row["decision"], "bindingGeneration": decision.get("bindingGeneration")}
    return None


def settings(db, rid):
    row = db.execute("""SELECT detail FROM work_run_event WHERE run=? AND kind='plan_revised'
                        ORDER BY id DESC LIMIT 1""", (rid,)).fetchone()
    return json.loads(row[0]).get("steps", {}) if row else {}


def cover_spec(directory, run, manifest, key, frame):
    from . import sku_library

    ref = next((item for item in manifest["references"] if item["kind"] == "asset" and item["key"] == key), None)
    if not ref:
        conflict("请选择本次清单里的完整图片")
    with sku_library.connect(directory.root) as db:
        original = sku_library.allow(db, run["asset"], "production", run["account"])
        asset = sku_library.allow(db, key, "production", run["account"])
        if (not asset["mime"].startswith("image/") or asset["version"] != ref["version"]
                or any(original[field] != asset[field] for field in ("sku", "variant"))):
            conflict("补图须为同款同变体的授权图片，换主体请另开运行")
        sku_library.verify_source_bytes(db, asset)
        return {"assetId": key, "assetVersion": asset["version"], "sourceSha256": asset["digest"], "frame": frame}


def update_step(db, run, nodes, steps, data, manifest, directory):
    key = data["node"]
    node = nodes.get(key)
    if not node or node["kind"] != "cover" or node["generation"] != data.get("expectedGeneration"):
        conflict("图像步骤或代次已变化，请核对计划")
    if not data.get("actor", "").strip():
        conflict("请填写本次决定人")
    step = steps.setdefault(key, {})
    action = data["change"]
    if action == "ask":
        if node["state"] not in {"pending", "claimed", "failed", "stopped"}:
            conflict("请在待处理的图像步骤提出补图")
        step["question"] = {"id": data["commandId"], "actor": data["actor"], "reason": data["evidence"]}
        reset(db, run["id"], [key])
        db.execute("UPDATE work_run_node SET state='needs_image' WHERE run=? AND key=?", (run["id"], key))
        return [key]
    if action == "answer":
        if (node["state"] != "needs_image" or not data.get("questionId")
                or data["questionId"] != step.get("question", {}).get("id")):
            conflict("补图问题不属于此运行或已经回答")
        step.pop("question")
    elif node["state"] == "needs_image":
        conflict("请先回答原补图问题")
    spec = cover_spec(directory, run, manifest, data.get("coverAssetId"), data.get("frame") or "fit")
    if step.get("cover") == spec and action != "answer":
        conflict("封面用图与构图没有变化")
    affected = impact(nodes, key, node["dependsOn"])
    if any(nodes[k]["state"] == "handoff" or (k != key and nodes[k]["state"] == "needs_image") for k in affected):
        conflict("请先处理受影响的人工交接或补图问题")
    step["cover"] = spec
    reset(db, run["id"], affected)
    return affected


def outcome_links(db, run, generation):
    """Expose identifiers only. The destination rechecks access to the version or source."""
    if generation is None or run["state"] != "completed":
        return []
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"creative_version", "creative_review"} <= tables:
        return []
    with_feedback = {"manual_delivery", "feedback_publication", "feedback_question"} <= tables
    result = []
    for version in db.execute("""SELECT id,number FROM creative_version
                                 WHERE work=? AND account=? AND run=? ORDER BY number DESC""",
                              (run["work"], run["account"], run["id"])):
        reviews = [json.loads(row[0]) for row in db.execute(
            "SELECT body FROM creative_review WHERE version=? ORDER BY rowid", (version["id"],))]
        items = []
        if with_feedback:
            for row in db.execute(
                """SELECT d.id,p.id AS publication,q.id AS question,q.disposition,
                   json_extract(p.body,'$.source') AS source FROM manual_delivery d
                   LEFT JOIN feedback_publication p ON p.account=d.account AND p.delivery=d.id
                   LEFT JOIN feedback_question q ON q.account=p.account AND q.publication=p.id
                   WHERE d.account=? AND d.work=? AND d.version=? AND d.generation=?""",
                (run["account"], run["work"], version["id"], generation),
            ):
                disposition = json.loads(row["disposition"] or "{}")
                items.append({"delivery": row["id"], "publication": row["publication"],
                              "simulation": row["source"] == "simulation", "question": row["question"],
                              "actor": disposition.get("actor"), "signal": disposition.get("signalId")})
        result.append({"id": version["id"], "number": version["number"],
                       "reviewers": [x["actor"] for x in reviews if x.get("actor")], "items": items})
    return result
