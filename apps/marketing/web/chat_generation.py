"""Per-turn marketing requirements, local evidence and explicit review. No model calls."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import re
import json
from urllib.parse import unquote

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from easel import operating_accounts_api
from easel.account_packages import AccountPackages
from easel.file_lock import FileLock
from easel.harnesses import store
from easel.skill_preferences import preference_outputs, read_preferences, SKILL_NAME


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill: str = Field(default="", max_length=160)
    expectedDigest: str = Field(default="", max_length=64)
    retryTurnId: str = Field(default="", max_length=160)


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sessionId: str
    baseDigest: str
    body: str | None = Field(None, max_length=2_000_000)
    review: dict | None = None
    unitId: str | None = Field(None, max_length=60)
    fileIndex: int | None = Field(None, ge=0)


def explicit_skill(text):
    match = re.match(r"^\s*(?:请执行\s+)?/([a-zA-Z0-9][a-zA-Z0-9_-]*)(?=[\s，,:：。]|$)", text)
    if match:
        return match[1]
    named = re.findall(r"(?m)^[^\n]{0,24}使用[^\n]{0,16}读取[^\n]{0,12}skills/builtin/([a-z0-9-]+)/SKILL\.md", text)
    if len(set(named)) == 1 and not re.search(r"(?:不要|禁止|无需|不必|不)\s*(?:使用|读取)", text):
        return named[0]
    return ""


def writing(text):
    if re.match(r"^(?:如何|怎样|怎么|介绍|解释|请解释|请介绍|什么是|为什么|能否解释|不要|别|无需|不需要)", text.strip()):
        return False
    from easel.generation_scope import writing_scope
    if writing_scope(text, allow_summary=True) != (False, None):
        return True
    return bool(re.search(r"(?:生成|创作|撰写|改写|制作|起草|润色|拟写|写|出稿|改稿|做一|排版|设计|整理|帮我做|画一).{0,60}"
                          r"(?:稿|文|帖|选题|卡片|海报|脚本|视频|图片|标题|封面|计划|矩阵|方案|简报|大纲|清单|推送|笔记|报告|口播|公众号|小红书|短剧|配图)", text))


def current_account(web, request):
    if request is None or not getattr(request, "cookies", {}).get(operating_accounts_api.cookie):
        return None
    account = operating_accounts_api.selected_account(web.OPERATING_ACCOUNTS, request)
    if not account:
        raise HTTPException(403, "经营账号已变化，请重新选择")
    return account


def _scope_file(web, session):
    return web.SESSIONS_DIR / "generation-scopes" / (sha256(session.encode()).hexdigest() + ".json")


def check_scope(web, scope, request):
    account = scope.get("accountId")
    if "accountId" not in scope:
        return
    if (account or None) != current_account(web, request):
        raise HTTPException(403, "请切回本轮使用的经营账号，或新建对话。原输入已保留。")
    if account and web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"] != scope.get("bindingGeneration"):
        raise HTTPException(409, "账号绑定已变更，请重新核对账号并新建对话。")


def account_scope(web, request):
    account = current_account(web, request)
    return {"accountId": account, "bindingGeneration": (
        web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"] if account else None)}


def preferences_root(web, request, expected):
    scope = account_scope(web, request)
    account = scope["accountId"]
    generation = scope["bindingGeneration"]
    if expected != (f"{account}_{generation}" if account else "local"):
        raise HTTPException(409, "账号或绑定已变化，请切回原账号并重新读取偏好")
    return preference_outputs(web.OPERATING_ACCOUNTS, web.OUTPUTS_DIR, account, generation)


def check_session(web, session, request):
    if not session:
        return
    # New browser session IDs pin the intended scope before the first upload or POST.
    # The cookie and current binding, not the ID, grant access.
    if getattr(request, "headers", {}).get("X-SM-Chat-Workspace") == "local":
        check_scope(web, {"accountId": None}, request)
    if session.startswith("smc_"):
        match = re.fullmatch(r"smc_(?:local|([a-zA-Z0-9_-]{1,128})_([0-9]{1,15}))_[a-z0-9]+", session)
        if not match:
            raise HTTPException(400, "会话标识无效，请新建对话")
        check_scope(web, {"accountId": match[1], "bindingGeneration": int(match[2]) if match[2] else None}, request)
    saved = store.read_json(_scope_file(web, session))
    check_scope(web, saved, request)
    if saved.get("objectRef") and saved.get("accountId"):
        from web.operations_inbox import generation
        if generation(web, request, saved.get("accountId") or "") != saved.get("bindingGeneration"):
            raise HTTPException(409, "账号绑定已变化，请重新打开原任务")


def require_receipt_scope(web, session, scope, object_ref):
    saved = store.read_json(_scope_file(web, session))
    if (any(k not in saved or k not in scope for k in ("accountId", "bindingGeneration"))
            or (saved["accountId"] or None) != (scope["accountId"] or None)
            or saved["bindingGeneration"] != scope["bindingGeneration"]
            or saved.get("objectRef") != object_ref):
        raise HTTPException(409, "无法确认原会话的账号、授权或任务归属")


def session_object(web, session):
    return store.read_json(_scope_file(web, session)).get("objectRef") if session else None


def pin_session(web, session, request, scope=None, *, admission=False, object_ref=None):
    path = _scope_file(web, session)
    with FileLock(path.with_suffix(".lock")):
        check_session(web, session, request)
        if scope is None:
            scope = account_scope(web, request)
        check_scope(web, scope, request)
        if not path.exists():
            store.write_json(path, {**scope, "objectRef": object_ref} if object_ref else scope)
        elif admission and session_object(web, session) != object_ref:
            raise HTTPException(409, "会话关联的任务不一致，请从原任务进入，或新建对话")
        return scope


def remove_session(web, session):
    _scope_file(web, session).unlink(missing_ok=True)


def _inputs(web, request, skill):
    from easel.generation_contract import resolve_installed_skill, package_skills
    account = current_account(web, request)
    context = AccountPackages(web.OPERATING_ACCOUNTS).generation_context(account) if account else {}
    skills, preferences = [], {}
    preference_root = preference_outputs(web.OPERATING_ACCOUNTS, web.OUTPUTS_DIR, account, context.get("binding_generation"))
    if skill:
        if not SKILL_NAME.fullmatch(skill):
            raise HTTPException(400, "技能名无效")
        skills.append(resolve_installed_skill(skill, skills_root=web.SKILLS_DIR))
    from easel.generation_capabilities import OPERATIONS
    if not skills or skills[0]["name"] not in OPERATIONS:
        skills.extend(package_skills(context.get("package"), skills_root=web.SKILLS_DIR, selected=skills))
    for item in skills:
        if not item["files"].get("SKILL.md"):
            continue
        try:
            values = read_preferences(web.PROJECT_ROOT, item["name"], outputs=preference_root)
        except (OSError, ValueError) as error:
            raise HTTPException(409, "技能偏好无法读取，请检查后重试") from error
        values = {key: value for key, value in values.items() if value}
        if values:
            preferences[item["name"]] = values
    return dict(**context, skills=skills, preferences=preferences,
                primary_skill=skills[0]["name"] if skill and skills else "")


def preview(web, request, skill):
    from easel.generation_contract import contract_summary, freeze_contract
    summary = contract_summary(freeze_contract(**_inputs(web, request, skill)))
    account = summary.get("accountId")
    return {"generationContract": summary,
            "accountName": web.OPERATING_ACCOUNTS.get(account)["displayName"] if account else ""}


def _record_path(web, turn):
    return web._job_event_file(turn).with_suffix(".generation.json")


def _input_digest(req):
    data = req.model_dump(mode="json", exclude={"turnId", "generation"})
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def read(web, request, turn, session, *, recover=False):
    owner = web._job_owner(turn, session, request)
    if not owner.get("generation"):
        raise HTTPException(404, "原会话没有可用的生成要求记录")
    record = store.read_json(_record_path(web, turn))
    if record.get("sessionId") != session or record.get("turnId") != turn:
        raise HTTPException(409, "原轮次的要求快照缺失，无法按当前规则代替")
    check_scope(web, record, request)
    if recover and "reply" not in record:
        path = _record_path(web, turn)
        with FileLock(path.with_suffix(".lock")):
            record = store.read_json(path)
            snapshot = store.read_json(web._turn_file(f"web:{session}"))
            if ("reply" not in record and snapshot.get("turn_id") == turn and snapshot.get("status") == "done"
                    and snapshot.get("clean_end") is True and isinstance(snapshot.get("text"), str)
                    and snapshot["text"].strip()):
                check_scope(web, record, request)
                text = snapshot["text"]
                record.update(reply=text, paths=_deliveries(text), revision=0)
                record["generationReport"], _ = _inspect(web, record, request)
                store.write_json(path, record)
    return record


def prepare(web, req, session, turn):
    from easel.generation_contract import contract_summary, render_contract, freeze_contract
    check_session(web, session, req._idea_request)
    selection = req.generation
    skill = explicit_skill(req.message)
    if selection and selection.retryTurnId:
        prior = read(web, req._idea_request, selection.retryTurnId, session)
        if prior.get("inputDigest") != _input_digest(req):
            raise HTTPException(409, "原始输入已变化，请作为新任务提交")
        contract = prior["generationContract"]
    else:
        if not selection and not skill and not writing(req.message):
            return ""
        if selection and selection.skill and skill and selection.skill != skill and "skill-" + selection.skill != skill:
            raise HTTPException(409, "所选技能和输入中的技能不同，请核对")
        skill = skill or (selection.skill if selection else "")
        inputs = _inputs(web, req._idea_request, skill)
        contract = freeze_contract(**inputs)
        if selection and selection.expectedDigest and selection.expectedDigest != contract_summary(contract)["digest"]:
            raise HTTPException(409, "经营账号、账号包或技能已变更，请核对本次要求后重试")
        # Only add this request to the exact rules just verified, without re-reading the account.
        contract = freeze_contract(**inputs, request=req.message, allow_summary=True)
        if contract["conflicts"]:
            raise HTTPException(409, "；".join(contract["conflicts"]) + "。请调整委托后再开始。")
    public = contract_summary(contract)
    req._generation = {
        "turnId": turn, "sessionId": session, "inputDigest": _input_digest(req),
        "accountId": public.get("accountId"), "bindingGeneration": public.get("bindingGeneration"),
        "generationContract": contract,
    }
    check_scope(web, req._generation, req._idea_request)
    return render_contract(contract, include_request=False)


def persist(web, req, owner):
    record = req._generation
    if req.objectRef:
        owner["objectRef"] = req.objectRef.model_dump()
    scope = {k: record[k] for k in ("accountId", "bindingGeneration")} if record else None
    owner["generationAccount"] = pin_session(
        web, owner["session_id"], req._idea_request, scope, admission=True, object_ref=owner.get("objectRef")
    )
    if record:
        owner["generation"] = True
        store.write_json(_record_path(web, record["turnId"]), record)


def _deliveries(text):
    # Read only explicit local delivery references. Never enumerate an output directory.
    links = re.finditer(r"(?<![\w:./])(?:outputs/|#/outputs/|/api/media/)([^\s`<>\[\]()，。；！？、\"']+)", text)
    return list(dict.fromkeys(unquote(m[1]).rstrip(".,;:") for m in links))


def _artifacts(web, request, paths):
    from easel.generation_contract import file_artifacts
    # A missing or unauthorized file must remain an unmet requirement, never
    # turn into a passed text-only report. Do not surface its private bytes.
    for path in paths:
        try:
            web._safe_output_path(path, request)
            yield from file_artifacts(web.OUTPUTS_DIR, [path])
        except (HTTPException, ValueError, OSError):
            yield {"name": Path(path).name, "content": b""}


@dataclass
class _Unit:
    key: str
    path: str
    body: str
    title: str
    assets: dict = field(default_factory=dict)
    placements: list = field(default_factory=list)


_AUXILIARY = re.compile(
    r"(?i)(?:^|[-_. ])(?:references?|sources?|plan|readme|notes?|transcript|timeline|manifest|"
    r"sidecar|image[-_]?plan|visual[-_]?review|gate[-_]?report|design[-_]?table)(?:$|[-_. ])|"
    r"参考(?:资料|文献|链接|来源)|原始材料|资料清单|编务说明|审校记录|审核记录|(?:图片|配图|拍摄)计划|转录|逐字稿|时间轴|"
    r"^(?:参考|资料|计划|图注|摘要|素材|来源|证据|说明|附录)(?:表|清单|说明)?(?:$|[-_ ])"
)
_MARK = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?(?:第[一二两三四五六七八九十百\d]+篇|"
                   r"(?:稿件|文章|成稿|正文)[ \t]*[一二两三四五六七八九十百\d]+)(?=[ \t：:、.｜|*—-]|$)")
_TITLE = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?(?:主)?标题(?:\*\*)?[：:][ \t]*(.+)$")
_H1 = re.compile(r"(?m)^#[ \t]+(?!来源\s*$|参考资料\s*$|出处\s*$)(.+)$")
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def _expected_count(text):
    match = re.search(r"(?:交付|提供|撰写|创作|生成|编写|写|完成|输出|共计|共|分别)\s*([1-9]\d{0,2}|[一二两三四五六七八九十])\s*篇", text)
    if not match:
        return None
    return int(match[1]) if match[1].isdigit() else "零一二三四五六七八九十".index(match[1].replace("两", "二"))


def _package(contract):
    from easel.generation_reports import REPORTS, STAGES
    primary = contract.get("primarySkill")
    mode = next((s.get("capability", {}).get("mode") for s in contract.get("skills", [])
                 if s["name"] == primary), None)
    forms = {r.get("format") for r in contract["requirements"] if r["kind"] == "structure"}
    return (mode in {"report", "staged", "operations"} or primary in {"video-to-article", "gzh-design", "video-production"}
            or bool(forms & (REPORTS.keys() | STAGES.keys() | {"report", "matrix", "article", "chapters", "clips"}))
            or bool(re.search(r"(?:一份|一个)(?:[^\n。]{0,14})(?:报告|材料包|资料包|素材包)", contract.get("request", ""))))


def _parts(text):
    # A literal Markdown example inside a code fence cannot open a new article.
    masked = re.sub(r"(?ms)^[ \t]*(```|~~~)[^\n]*\n.*?(?:^[ \t]*\1[^\n]*$|\Z)|<!--.*?-->",
                    lambda m: " " * len(m[0]), text)
    for pattern in (_MARK, _TITLE, _H1):
        starts = [m.start() for m in pattern.finditer(masked)]
        if len(starts) >= 2:
            return [text[i:j].strip() for i, j in zip(starts, starts[1:] + [len(text)])]
    return [text]


def _title(body):
    match = _TITLE.search(body) or _H1.search(body)
    if match:
        return _MARK.sub("", match[1], count=1).strip(" *：:、.｜|—-")
    marker = _MARK.match(body)
    return body[marker.end():].split("\n", 1)[0].strip(" ：:、.｜|*—-") if marker else ""


def _local_link(link, document):
    value = unquote(link.strip().strip("<>"))
    for prefix in ("outputs/", "#/outputs/", "/api/media/"):
        if value.startswith(prefix):
            return value[len(prefix):]
    if document and not value.startswith(("/", "#")) and ":" not in value and ".." not in Path(value).parts:
        return (Path(document).parent / value).as_posix()
    return None


def _bind_images(unit, material):
    from easel.generation_evidence import visible_body, FOOTER
    from web.manuscript_generation import _public_url
    prose = FOOTER.split(unit.body, maxsplit=1)[0].strip()
    last = 0
    for position, paragraph in enumerate(re.split(r"\r?\n(?:[ \t]*\r?\n)+", prose), 1):
        narrative = re.sub(r"(?m)^[ \t]*(?:图源|图片来源|许可|使用范围)[：:].*$", "", paragraph)
        if visible_body(narrative, unit.title):
            last = position
        images = list(_IMAGE.finditer(paragraph))
        for image in images:
            path = _local_link(image[2], unit.path)
            if not path:
                continue
            item = material(path)
            cover = image[1].startswith("封面") or Path(path).stem.lower() in {"cover", "封面"}
            if unit.assets.get(path, {}).get("role") == "cover":
                cover = True
            unit.assets[path] = {**item, "role": "cover" if cover else "body"}
            if cover or not last:
                continue
            proof = {"name": Path(path).name, "path": path, "position": last, "caption": image[1]}
            if len(images) == 1:
                source = re.search(r"(?:图片来源|图源)[：:]\s*(https?://[^\s，。；)]+)", paragraph)
                license_text = re.search(r"(?:许可|使用范围)[：:][ \t]*([^\n；]+)", paragraph)
                if source and _public_url(source[1]):
                    proof["source"] = source[1]
                if license_text:
                    proof["license"] = license_text[1].strip()
            unit.placements.append(proof)


def _fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _unit_report(web, record, unit, review, multi):
    from easel.generation_contract import evaluate_contract
    from web.manuscript_generation import _public_url, article_citations
    contract = record["generationContract"]
    summary = re.search(r"(?m)^[ \t]*(?:\*\*)?(?:分享摘要|摘要)(?:\*\*)?[：:][ \t]*(.+)$", unit.body)
    footer = any(r.get("kind") == "required" and r.get("value") == "## 来源" for r in contract["requirements"])
    sources = article_citations(unit.body, footer_only=footer)
    if not footer:
        sources.extend(url for url in re.findall(r"(?<!\!)\[[^\]]+\]\((https?://[^\s)]+)\)", unit.body)
                       if _public_url(url))
    revision = {"turnId": record["turnId"]}
    if multi:
        revision["unit"] = unit.key
    else:
        revision["revision"] = record.get("revision", 0)
    value = summary[1].strip(" *") if summary else ""
    if contract.get("summaryOnly"):
        value = re.sub(r"^(?:分享)?摘要[：:]\s*", "", unit.body.strip())
        if summary:
            value = summary[1].strip(" *")
    return evaluate_contract(contract, body=unit.body, title=unit.title, artifacts=unit.assets.values(),
                             business_context=web, sources=list(dict.fromkeys(sources)), placements=unit.placements,
                             summary=value, revision=revision, review=review)


def _block(report, gap):
    report["checks"].append(dict(id=_fingerprint(gap)[:16], kind="missing", mode="hard", status="blocked",
                                 source="交付归属", message=gap, actual=None, expected=None))
    report["status"] = "blocked"


def _inspect(web, record, request, review=None, unit_id=None):
    contract = record["generationContract"]
    paths = record["paths"]
    cache = dict(zip(paths, _artifacts(web, request, paths)))
    def material(path):
        if path not in cache:
            cache[path] = next(_artifacts(web, request, [path]))
        return cache[path]

    texts = []
    for path, item in cache.items():
        if Path(path).suffix.lower() in web.EDITABLE_TEXT_EXTS:
            try:
                texts.append((path, item["content"].decode("utf-8-sig")))
            except UnicodeError:
                item["content"] = b""
    expected = _expected_count(contract.get("request", ""))
    package = _package(contract) and (expected or 1) <= 1
    main = [(path, text) for path, text in texts if not _AUXILIARY.search(Path(path).stem)]
    units, gaps = [], []
    if package:
        # Structure checks still receive every actual file; supporting documents
        # never lengthen the article, provide its summary or supply its citations.
        if contract.get("primarySkill") == "video-to-article" and not main:
            gaps.append("转录或附属材料不能作为文章正文，请补交成稿。")
        primary = next(iter(main), ("", record.get("edit", record["reply"])))
        main = [primary] if primary[0] else []
        units.append(_Unit("0.0", *primary, _title(primary[1])))
    else:
        if texts and not main:
            gaps.append("只有参考、计划或附属文件，无法确认正文，请标明稿件。")
        for i, (path, text) in enumerate(main or [("", record.get("edit", record["reply"]))]):
            for j, section in enumerate(_parts(text)):
                units.append(_Unit(f"{i}.{j}", path, section, _title(section)))
    multi = len(units) > 1
    if expected and len(units) != expected:
        gaps.append(f"本轮要求 {expected} 篇，识别到 {len(units)} 篇。请按篇标明标题和对应文件。")
    for unit in units:
        if multi and not unit.title:
            gaps.append(f"{unit.path or '合并稿'} 第 {int(unit.key.split('.')[1]) + 1} 篇缺少可识别标题。")
        if unit.path:
            unit.assets[unit.path] = material(unit.path)
        _bind_images(unit, material)
        for ref in re.findall(r"(?<!!)\[[^\]]*\]\(([^)]+)\)", unit.body):
            target = _local_link(ref, unit.path)
            if target and Path(target).name == "visual_review.json":
                unit.assets[target] = {**material(target), "role": "review"}

    for path in paths:
        if any(path in unit.assets for unit in units):
            continue
        targets = [unit for unit in units if unit.path and Path(unit.path).parent == Path(path).parent]
        if not multi:
            targets = units
        if multi and Path(path).name == "visual_review.json" and len(targets) != 1:
            try:
                hashes = json.loads(cache[path]["content"]).get("originals")
                if isinstance(hashes, list) and hashes and all(isinstance(x, str) for x in hashes):
                    targets = [unit for unit in units if sorted(hashes) == sorted(
                        sha256(item["content"]).hexdigest()
                        for item in unit.assets.values() if item.get("role") == "body")]
            except (AttributeError, RecursionError, ValueError):
                pass
        if multi and not cache[path]["content"]:
            gaps.append(f"「{Path(path).name}」不可读，请恢复实物并重新核对归属。")
        if len(targets) == 1:
            role = "review" if Path(path).name == "visual_review.json" else (
                "cover" if Path(path).stem.lower() in {"cover", "封面"} else "")
            targets[0].assets[path] = {**cache[path], "role": role}
        elif path.endswith("visual_review.json") or not _AUXILIARY.search(Path(path).stem):
            gaps.append(f"无法确定「{Path(path).name}」属于哪篇，请在对应正文中明确链接。")

    previous = record.get("generationReport") or {}
    old = {entry["id"]: entry["report"] for entry in previous.get("units", [])}
    if not multi:
        if unit_id:
            raise HTTPException(409, "稿件分组已变化，请重新核对")
        report = _unit_report(web, record, units[0], review or previous.get("review"), False)
        for gap in gaps:
            _block(report, gap)
        return report, main

    if review and not any(unit.key == unit_id for unit in units):
        raise HTTPException(409, "请指定要审校的稿件，不能整批确认")
    entries = []
    for unit in units:
        prior = old.get(unit.key, {}).get("review")
        decision = review if unit.key == unit_id and review else prior
        report = _unit_report(web, record, unit, decision, True)
        entries.append(dict(id=unit.key, title=unit.title or Path(unit.path).name, path=unit.path, report=report))
    checks = [dict(id=u["id"], kind="review", mode="hard", source="分篇核对",
                   status=u["report"]["status"], message=u["title"], actual=None, expected=None) for u in entries]
    # Bind the batch to its listed files (including auxiliary documents) and
    # every independent result. Counts and human approvals never cross articles.
    artifacts = [{"name": Path(path).name, "pathDigest": sha256(path.encode()).hexdigest(),
                  "digest": sha256(cache[path]["content"]).hexdigest(), "size": len(cache[path]["content"]),
                  "kind": "file", "role": ""} for path in paths]
    status = next((s for s in ("blocked", "review", "unconfigured") if any(c["status"] == s for c in checks)), "passed")
    image_uses = {}
    for entry in entries:
        for item in entry["report"]["artifacts"]:
            if item["kind"] == "image" and item.get("role") == "body":
                image_uses.setdefault(item["digest"], set()).add(entry["id"])
    reused = [sorted(ids) for ids in image_uses.values() if len(ids) > 1]
    batch = dict(status=status, checks=checks, units=entries, contractDigest=contract["digest"], artifacts=artifacts,
                 reusedImages=reused)
    for gap in gaps:
        _block(batch, gap)
    batch["digest"] = _fingerprint([contract["digest"], artifacts, gaps,
                                    [[u["id"], u["report"]["digest"], u["report"]["review"]] for u in entries]])
    return batch, main


def finish(web, req, reply):
    record = req._generation
    if not record:
        return
    record.update(reply=reply, paths=_deliveries(reply), revision=0)
    path = _record_path(web, record["turnId"])
    with FileLock(path.with_suffix(".lock")):
        store.write_json(path, record)
        check_scope(web, record, req._idea_request)
        record["generationReport"], _ = _inspect(web, record, req._idea_request)
        store.write_json(path, record)


def public_result(web, record, request):
    from easel.generation_contract import contract_summary
    result = {"generationContract": contract_summary(record["generationContract"]),
              "generationReport": record.get("generationReport"), "paths": record.get("paths", []),
              "turnId": record["turnId"], "revision": record.get("revision", 0)}
    if "edit" in record:
        result["edit"] = record["edit"]
    prior_reviews = {}
    for item in record.get("history", []):
        saved = item.get("report") or {}
        for row in saved.get("units") or [{"id": "", "report": saved}]:
            old_review = row["report"].get("review")
            if old_review:
                history = prior_reviews.setdefault(row["id"], [])
                if not history or history[-1] != old_review:
                    history.append(old_review)
    result["reviewHistory"] = prior_reviews
    if "reply" in record:
        result["replyDigest"] = sha256(record["reply"].encode()).hexdigest()
        previous = record.get("generationReport") or {}
        try:
            current, texts = _inspect(web, record, request)
            result["stale"] = current["digest"] != previous.get("digest")
            if not result["stale"] and current["status"] != previous.get("status"):
                if previous.get("review"):
                    prior_reviews.setdefault("", []).append(previous["review"])
                # Older approvals without explicit decisions remain in the
                # immutable record but no longer certify this delivery.
                result["generationReport"] = current
            if len(texts) > 1:
                result["documents"] = [{"path": p, "body": body} for p, body in texts]
            if len(texts) == 1 and texts[0][1]:
                result["fileBody"] = texts[0][1]
        except (HTTPException, OSError, ValueError):
            result["stale"] = True
    check_scope(web, record, request)
    result["deliveryReady"] = (not result.get("stale") and
                               (result["generationReport"] or {}).get("status") == "passed")
    return result


def recheck(web, request, turn, edit):
    path = _record_path(web, turn)
    with FileLock(path.with_suffix(".lock")):
        record = read(web, request, turn, edit.sessionId)
        if "reply" not in record:
            raise HTTPException(409, "本轮尚无已完成的交付物")
        previous = record.get("generationReport") or {}
        if previous.get("digest", "") != edit.baseDigest:
            raise HTTPException(409, "其他窗口已经复验，请重新读取最新结果")
        prior_edit, prior_paths = record.get("edit"), list(record["paths"])
        if edit.body is not None or edit.review is not None:
            current, texts = _inspect(web, record, request)
            if current["digest"] != edit.baseDigest:
                raise HTTPException(409, "交付文件已变化，请重新读取后核对")
        if edit.body is not None:
            if edit.review is not None:
                raise HTTPException(409, "请先保存修订并检查，再审核新版本")
            if texts:
                index = 0 if len(texts) == 1 and edit.fileIndex is None else edit.fileIndex
                if index is None or index >= len(texts):
                    raise HTTPException(409, "请指定本次要修改的原文件")
                original = texts[index][0]
                old_hash = sha256(web._safe_output_path(original, request).read_bytes()).hexdigest()
                identifier = sha256(original.encode()).hexdigest()
                checked = next((item for item in current["artifacts"] if item.get("pathDigest") == identifier), None)
                if not checked or old_hash != checked["digest"]:
                    raise HTTPException(409, "原稿版本已变化，请重新检查")
                copied = web.api_output_edit_copy(web.OutputEditCopyRequest(
                    path=original, sha256=old_hash, content=edit.body), request=request)
                record["paths"][record["paths"].index(original)] = copied["path"]
            else:
                record["edit"] = edit.body
            record["revision"] += 1
        report, _ = _inspect(web, record, request, edit.review, edit.unitId)
        if edit.review is not None:
            def target(batch):
                return next((u["report"] for u in batch.get("units", []) if u["id"] == edit.unitId), batch)
            selected = target(report)
            if edit.review.get("digest") != selected["digest"]:
                raise HTTPException(409, "审校意见与稿件版本不符，请逐篇核对")
            if target(previous).get("review") and not selected.get("review"):
                raise HTTPException(409, "新审校结论不完整，保留原版决定")
        check_scope(web, record, request)
        if previous:
            record.setdefault("history", []).append({"report": previous, "edit": prior_edit, "paths": prior_paths})
        record["generationReport"] = report
        store.write_json(path, record)
        return public_result(web, record, request)
