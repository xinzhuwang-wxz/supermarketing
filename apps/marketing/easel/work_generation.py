"""Account-owned generation inputs and checks for run artifacts and creative versions."""

import json
import os
from pathlib import Path

from fastapi import HTTPException

from . import generation_contract as generation
from .account_packages import AccountPackages
from .skill_preferences import preference_outputs, read_preferences


APP = Path(__file__).resolve().parents[1]
SKILLS = APP / "skills" / "builtin"
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS work_generation_contract(
       run TEXT PRIMARY KEY REFERENCES work_run(id), snapshot TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS work_generation_check(
       artifact TEXT PRIMARY KEY REFERENCES work_run_artifact(id), report TEXT NOT NULL)""",
)


def resolve_method_skill(name):
    """Resolve the method within the built-in namespace, refusing ambiguous short IDs."""
    roots = dict(skills_root=SKILLS.parent, builtin_root=SKILLS)
    installed = generation.resolve_installed_skill(name, **roots)
    canonical = installed["name"]
    if name != canonical:
        # A short ID must lead to the same unique installation as its full name.
        installed = generation.resolve_installed_skill(canonical, **roots)
    elif not name.startswith("skill-") and (SKILLS / ("skill-" + name) / "SKILL.md").is_file():
        raise HTTPException(409, "技能短名有多个来源，请核对完整技能名称")
    if not installed["files"].get("SKILL.md") or not (SKILLS / canonical / "SKILL.md").is_file():
        raise HTTPException(404, "找不到唯一的内置主技能，请核对方法和安装来源")
    return installed


def freeze(directory, db, account, work, rid, compiled, context):
    package = AccountPackages(directory).generation_context(account, compiled["packageVersion"])
    # A package's private examples are not automatically eligible for an outbound prompt.
    try:
        installed = resolve_method_skill(compiled.get("skill"))
        declared = generation.package_skills(package["package"], skills_root=SKILLS.parent, builtin_root=SKILLS,
                                             selected=[installed])
    except (ValueError, OSError, HTTPException) as exc:
        raise HTTPException(409, "无法固定原方法的主技能或账号包参考技能，请核对安装来源") from exc
    fields = {item["field"] for item in context["references"] if item["kind"] == "package"}
    package["package"]["fields"] = {
        key: value for key, value in package["package"]["fields"].items() if key in fields
    }
    task = db.execute("""SELECT c.goal,w.title,c.success FROM work_ref w JOIN campaign c ON c.id=w.campaign
                         JOIN allocation_work a ON a.id=w.id WHERE w.id=? AND a.account=?""",
                      (work, account)).fetchone()
    if not task:
        raise HTTPException(409, "原工作缺少本账号的活动写作任务")
    try:
        skills = [installed, *declared]
        preferences = {}
        preference_root = preference_outputs(directory, Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or APP / "outputs"),
                                             package["account_id"], package["binding_generation"])
        for item in skills:
            if not item["files"].get("SKILL.md"):
                continue
            prefs = read_preferences(APP, item["name"], outputs=preference_root)
            if any(prefs.values()):
                preferences[item["name"]] = prefs
        contract = generation.freeze_contract(
            **package, skills=skills, primary_skill=installed["name"], preferences=preferences,
            request=("本次工作生成待审稿，不外发。\n"
                     f"活动目标：{task[0]}\n作品任务：{task[1]}\n验收要求：{task[2]}\n表达方向：{compiled['expressionBrief']['direction']}"),
            workflow={"work": work, "run": rid, "manifest": context["manifestId"], "compile": compiled["compileId"]},
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "无法固定本号技能、偏好或生成要求，请核对配置") from exc
    if contract["gaps"] or contract["conflicts"]:
        raise HTTPException(409, "、".join(contract["gaps"] + contract["conflicts"]))
    db.execute("INSERT INTO work_generation_contract VALUES(?,?)", (rid, json.dumps(contract, ensure_ascii=False)))
    return contract["digest"]


def snapshot(db, run):
    """A missing snapshot for an admitted contract is not a legacy run."""
    if not run:
        return None
    marker = db.execute("""SELECT json_extract(detail,'$.generationDigest') FROM work_run_event
                           WHERE run=? AND kind='admitted' LIMIT 1""", (run["id"],)).fetchone()
    row = db.execute("SELECT snapshot FROM work_generation_contract WHERE run=?", (run["id"],)).fetchone()
    if not row and (not marker or not marker[0]):
        return None
    try:
        contract = json.loads(row[0]) if row else {}
        if (not marker or not marker[0] or contract.get("digest") != marker[0]
                or contract["accountId"] != run["account"] or contract["packageVersion"] != run["package"]
                or contract["workflow"] != {"work": run["work"], "run": run["id"],
                                            "manifest": run["manifest"], "compile": run["compile"]}):
            raise ValueError
        generation.render_contract(contract, include_skills=False)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(409, "原执行的生成要求快照缺失或已变化，请核查原版本") from exc
    return contract


def require_binding(directory, contract):
    if contract and directory.get(contract["accountId"])["bindingGeneration"] != contract["bindingGeneration"]:
        raise HTTPException(409, "经营账号绑定已变化，请按新绑定重新准备工作")


def check_node(db, run, node, artifact, name, content):
    contract = snapshot(db, run)
    if not contract:
        return None
    key = node["key"]
    report = generation.evaluate_contract(
        contract, body=content.decode("utf-8") if key == "body" else "",
        artifacts=[{"name": name, "role": key, "content": content}],
        revision={"run": run["id"], "node": key, "generation": node["generation"], "artifact": artifact},
    )
    # Only evaluate a complete deliverable's text on the body node. Media, placements,
    # external evidence and editorial checks need the actual assembled version.
    kinds = {"artifact", "missing", "snapshot", "conflict"}
    if key == "body":
        kinds.update({"length", "forbidden", "required"})
    checks = [item for item in report["checks"] if item["kind"] in kinds]
    outcome = {"checks": checks, "blocked": any(c["status"] == "blocked" for c in checks),
               "counts": report["counts"], "digest": report["digest"], "contractDigest": contract["digest"]}
    db.execute("INSERT INTO work_generation_check VALUES(?,?)", (artifact, json.dumps(outcome, ensure_ascii=False)))
    return outcome


def review_creative(store, db, row, body, review=None):
    if not row["run"]:
        return {}
    run = store.runs.run(db, row["account"], row["work"], row["run"])
    contract = snapshot(db, run)
    if not contract:
        return {}
    require_binding(store.directory, contract)
    vid = row["id"]
    if review is None:
        saved = db.execute("SELECT body FROM creative_generation_review WHERE version=?", (vid,)).fetchone()
        review = json.loads(saved[0]) if saved else None
    files = [store.blob(db, vid, f[0]) for f in db.execute(
        "SELECT key FROM creative_file WHERE version=? ORDER BY key", (vid,)
    )]
    material = body["materials"]
    source = material["photograph"]
    artifacts, placements = [], []
    sources = [{"id": source["sourceSha256"]}]
    for part in (material.get("detailPhoto"), material.get("interview"), material.get("replacementCover")):
        if part:
            sources.append({"id": part["sha256"]})
    sources += [{"id": clip["sourceSha256"]} for clip in material.get("footage", [])]
    notes = body.get("notes") or {}
    markdown = next((f["content"] for f in files if f["key"] == "body"), b"")
    has_detail = any(f["key"] == "detail" for f in files)
    paragraphs = body["paragraphs"]
    for f in files:
        key = f["key"]
        picture = key in ("photo", "detail")
        role = "body" if picture else key.split("-", 1)[0]
        item = {"name": f["name"], "content": f["content"], "role": role}
        if key.startswith("card-") and (position := body.get("cardPositions", {}).get(key)):
            # The renderer records the actual paragraph, including continuation pages.
            image = "detail" if has_detail and position % 2 == 0 else "photo"
            original = material.get("detailPhoto") if image == "detail" else None
            placements.append({"name": f["name"], "position": position,
                               "source": {"id": original["sha256"] if original else source["sourceSha256"]},
                               "caption": notes.get(image + "Caption"), "license": notes.get(image + "License")})
        if picture and b"](" + f["name"].encode() + b")" in markdown:
            # The article renderer inserts the second photo after paragraph three.
            # Cards alternate photos by paragraph, irrespective of continuation pages.
            if key == "detail" and body["format"] != "article" and len(paragraphs) < 2:
                item["role"] = "attachment"
            else:
                position = 1 if key == "photo" else min(3, len(paragraphs)) if body["format"] == "article" else 2
                detail = material.get("detailPhoto") if key == "detail" else None
                placements.append({"name": f["name"], "position": position,
                                   "source": {"id": detail["sha256"] if detail else source["sourceSha256"]},
                                   "caption": notes.get(key + "Caption"), "license": notes.get(key + "License")})
        artifacts.append(item)
    if contract.get("primarySkill"):
        # Keep the historical placement payload stable for pre-primary snapshots.
        digests = {f["name"]: f["digest"] for f in files}
        for placement in placements:
            placement["sha256"] = digests[placement["name"]]
    report = generation.evaluate_contract(
        contract, title=body["title"], body="\n\n".join(paragraphs), artifacts=artifacts, summary=notes.get("summary", ""),
        placements=placements, sources=sources, revision={"version": vid, "work": row["work"], "run": row["run"]},
        review=review,
    )
    return {"generationContract": generation.contract_summary(contract), "generationReport": report}


def require_passed(result):
    report = result.get("generationReport")
    if report and report["status"] != "passed":
        reasons = [c["message"] for c in report["checks"] if c["status"] == "blocked"]
        raise HTTPException(409, "交稿要求未满足，请先修正并重验：" + reasons[0] if reasons else "请先完成本版逐项审校并提交依据")
