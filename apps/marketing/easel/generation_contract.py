"""Private, JSON-serializable generation inputs and deterministic delivery checks.

Callers own authorization, persistence and human identity. Nothing here dispatches a
model, changes a draft, or grants publication rights.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

from .generation_evidence import (
    file_artifacts as file_artifacts,
    inspect_delivery,
    image_issues,
    delivery_count,
    substantive,
)

COUNTS = {
    "length": "正文去空白字数",
    "images": "图片数",
    "videos": "视频数",
    "audio": "音频数",
    "sources": "来源数",
    "placements": "图位数",
}
TEXT = {
    "required": "必含",
    "forbidden": "禁用",
    "role": "媒体角色",
    "file": "交付文件",
    "review": "独立审校",
}
PRODUCTION = ("audience", "rules", "examples", "counterexamples", "preferences", "delivery")
SKILL_LIMIT = 512 * 1024


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_encode(value).encode()).hexdigest()


def _fold(text):
    return normalize("NFKC", text).casefold()


def _text(value, limit):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and "\x00" not in value


def validate_rules(rules, *, attributed=False):
    """Validate declarations at the version boundary. No natural-language inference."""
    if not isinstance(rules, (list, tuple)) or len(rules) > 64:
        raise ValueError("每组最多声明 64 条生成要求")
    result = []
    for index, item in enumerate(rules, 1):
        label = f"第 {index} 条生成要求"
        kind = item.get("kind") if isinstance(item, dict) else None
        if not isinstance(kind, str) or kind not in COUNTS and kind not in TEXT and kind != "summary":
            raise ValueError(label + "类型无效")
        keys = {"kind", "mode", "platform"} | ({"min", "max"} if kind in COUNTS else {"value"})
        if kind == "summary":
            keys.remove("value")
        if kind == "review":
            keys.add("rework")
            if not _text(item.get("rework", "-"), 1000):
                raise ValueError(label + "请填写具体返工方式")
        if kind == "length":
            keys.add("metric")
            if item.get("metric", "characters") not in ("characters", "visible"):
                raise ValueError(label + "字数口径无效")
        if kind in ("images", "videos", "audio", "placements"):
            keys.add("role")
            if not _text(item.get("role", "-"), 80):
                raise ValueError(label + "媒体角色无效")
        if kind == "placements":
            keys.add("evidence")
            evidence = item.get("evidence", [])
            if (
                not isinstance(evidence, list)
                or len(evidence) > 3
                or any(k not in ("source", "caption", "license") for k in evidence)
            ):
                raise ValueError(label + "图位凭据无效")
        if attributed:
            keys.add("source")
        if set(item) - keys or item.get("mode", "hard") not in ("hard", "reference"):
            raise ValueError(label + "字段或模式无效")
        if not _text(item.get("platform", "*"), 80) or not _text(item.get("source", "-"), 500):
            raise ValueError(label + "平台或来源无效")
        if kind in COUNTS:
            bounds = [item[k] for k in ("min", "max") if k in item]
            if not bounds or any(type(n) is not int or not 0 <= n <= 10_000_000 for n in bounds):
                raise ValueError(label + "请设置 0–10000000 的整数上下限")
            if item.get("min", 0) > item.get("max", 10_000_000):
                raise ValueError(label + "下限超过上限")
        elif kind != "summary" and not _text(item.get("value"), 1000):
            raise ValueError(label + "请填写 1–1000 字的要求")
        elif kind == "file" and (re.search(r"[/\\\r\n]", item["value"]) or item["value"] in (".", "..")):
            raise ValueError(label + "请填写文件名，省略目录")
        result.append({k: v.strip() if isinstance(v, str) else v for k, v in item.items()})
    return result


def load_skill(path: Path, name=None):
    """Load an explicitly selected skill directory. Never follow links outside it."""
    root = Path(path)
    if root.name == "SKILL.md":
        root = root.parent
    files, missing = {}, []
    remaining = SKILL_LIMIT
    paths = [root / "SKILL.md"]
    if (root / "generation.json").exists():
        paths.append(root / "generation.json")
    refs = root / "references"
    if refs.is_symlink():
        missing.append("references")
    else:
        paths.extend(
            sorted(
                p
                for p in refs.rglob("*")
                if p.suffix.lower()
                in {
                    ".md",
                    ".mdx",
                    ".txt",
                    ".json",
                    ".yml",
                    ".yaml",
                    ".csv",
                    ".rst",
                    ".toml",
                }
            )
        )
    for file in paths:
        key = file.relative_to(root).as_posix()
        try:
            if not file.is_file() or file.is_symlink() or not file.resolve().is_relative_to(root.resolve()):
                raise ValueError
            with file.open("rb") as stream:
                raw = stream.read(remaining + 1)
            if len(raw) > remaining:
                raise ValueError
            files[key] = raw.decode("utf-8")
            remaining -= len(raw)
        except (OSError, ValueError, RuntimeError):
            missing.append(key)
    return {"name": name or root.name, "files": files, "missing": missing}


_INSTALLED = Path(__file__).resolve().parents[1] / "skills"
_SKILL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}")


def resolve_installed_skill(name, *, skills_root=None, builtin_root=None):
    """Resolve a logical ID under the application's two installed skill roots only."""
    if not isinstance(name, str) or not _SKILL_ID.fullmatch(name):
        raise ValueError("请使用已安装的技能名称，不能填写目录或文件路径")
    root = Path(skills_root) if skills_root else _INSTALLED
    builtin = Path(builtin_root) if builtin_root else root / "builtin"
    editorial = root / "editorial"
    missing = {"name": name, "files": {}, "missing": ["SKILL.md"]}
    if root.is_symlink():
        return missing

    def candidate(base, key):
        folder = base / key
        if base.is_symlink() or folder.is_symlink() or (folder / "SKILL.md").is_symlink():
            return False
        if not (folder / "SKILL.md").is_file():
            return None
        if folder.resolve().parent != base.resolve():
            return False
        return folder

    matches = [path for base in (builtin, editorial) if (path := candidate(base, name)) is not None]
    if not matches and not name.startswith("skill-"):
        alias = candidate(builtin, "skill-" + name)
        if alias is not None:
            matches.append(alias)
    if len(matches) > 1:
        return {**missing, "missing": ["同名技能来源冲突，请核对安装版本"]}
    return load_skill(matches[0]) if matches and matches[0] else missing


def package_skills(package, *, skills_root=None, builtin_root=None, selected=()):
    """Only explicit, delimited skill IDs select installed files. Free prose is not a path."""
    declared = ((package or {}).get("fields") or {}).get("skills", "")
    seen = {item["name"] for item in selected}
    result = []
    for token in re.split(r"[，,、;；\n\r]+", declared or ""):
        name = token.strip().removeprefix("/")
        if not _SKILL_ID.fullmatch(name) or name in seen or "skill-" + name in seen:
            continue
        item = resolve_installed_skill(name, skills_root=skills_root, builtin_root=builtin_root)
        if item["name"] not in seen:
            result.append(item)
            seen.add(item["name"])
    return result


def _skill_snapshot(item):
    if isinstance(item, str):
        item = {"name": item}
    files = dict(item.get("files") or {})
    missing = list(item.get("missing") or [])
    for path, content in list(files.items()):
        if not isinstance(content, str):
            del files[path]
            missing.append(path)
    if not files.get("SKILL.md", "").strip():
        missing.append("SKILL.md")
    for match in re.finditer(
        r"(?:^|[\s(`])(?:\./)?(references/[\w./-]+\.(?:md|txt|json|yaml|yml))\b", files.get("SKILL.md", "")
    ):
        if match[1] not in files:
            missing.append(match[1])
    return dict(
        name=item["name"],
        files=files,
        missing=sorted(set(missing)),
        status="missing" if missing else "loaded",
        digest=_digest(files),
    )


def _skill_rules(path, content, request, active):
    if path == "generation.json":
        from .generation_delivery import task_rules

        spec = json.loads(content)
        if isinstance(spec, dict):
            return task_rules(spec, request, active, validate_rules)
        return validate_rules(spec)
    if not path.endswith(".md"):
        return []
    marker = r"(?m)^ *```generation-requirements[ \t]*\r?$"
    blocks = re.findall(marker + r"\n([\s\S]*?)^ *```[ \t]*\r?$", content)
    if len(blocks) != len(re.findall(marker, content)):
        raise ValueError("声明代码块未闭合")
    return [rule for block in blocks for rule in validate_rules(json.loads(block))]


def _conflicts(rules):
    hard = [r for r in rules if r["mode"] == "hard"]
    for low in hard:
        kind = low["kind"]
        if kind not in COUNTS or not low.get("min"):
            continue
        for high in hard:
            if high["kind"] != kind or "max" not in high:
                continue
            if high.get("role") and high["role"] != low.get("role"):
                continue
            if high.get("metric") == "visible" and low.get("metric") != "visible":
                continue
            if not set(high.get("evidence", [])) <= set(low.get("evidence", [])):
                continue
            if low["min"] > high["max"]:
                upper = f"（范围 {low['min']}–{low['max']}）" if "max" in low else ""
                label = "净正文字数" if low.get("metric") == "visible" else COUNTS[kind]
                yield f"{label}范围冲突，{low['source']} 下限 {low['min']}{upper} 超过 {high['source']} 上限 {high['max']}"
                break
    # A placed image consumes one actual image, and distinct media roles cannot
    # be fulfilled by the same deliverable.
    for kind in ("images", "videos", "audio"):
        minima = {}
        for rule in hard:
            if rule["kind"] != kind and not (kind == "images" and rule["kind"] == "placements"):
                continue
            role = rule.get("role", "")
            bound = rule.get("min", 0)
            if role == "cover" and bound and rule["kind"] == "placements":
                yield "封面不能作为正文图位，请改用正文配图"
            minima[role] = max(bound, minima.get(role, 0))
        total = max(minima.get("", 0), sum(n for role, n in minima.items() if role))
        for rule in hard:
            if rule["kind"] != kind or "max" not in rule:
                continue
            minimum = minima.get(rule["role"], 0) if rule.get("role") else total
            if minimum > rule["max"]:
                yield f"{COUNTS[kind]}按角色与图位至少需要 {minimum}，超过 {rule['source']} 上限 {rule['max']}"
    for required in (r for r in hard if r["kind"] == "required"):
        for forbidden in (r for r in hard if r["kind"] == "forbidden"):
            if _fold(forbidden["value"]) in _fold(required["value"]):
                yield f"{required['source']} 必含「{required['value']}」与 {forbidden['source']} 禁用「{forbidden['value']}」冲突"
                break


def package_readiness(requirements, platform):
    """Candidate drafts may be incomplete. New active versions need a delivery test and a review plan."""
    hard = [
        dict(r, mode="hard", source="账号包")
        for r in requirements
        if r.get("mode", "hard") == "hard" and r.get("platform", platform) == platform
    ]
    issues = list(_conflicts(hard))
    if not any(
        rule["kind"] == "length"
        and max(rule.get("min", 0), rule.get("max", 0)) > 1
        or rule["kind"] in ("images", "videos", "audio", "placements")
        and rule.get("min", 0) > 0
        or rule["kind"] == "file"
        and Path(rule["value"]).suffix
        or rule["kind"] == "summary"
        for rule in hard
    ):
        issues.append("请为本平台设置正文长度范围、必交媒体数量、正文图位、分享摘要或具体交付文件名（含扩展名）")
    review = [rule for rule in hard if rule["kind"] == "review"]
    if not review or not all(_specific(rule["value"], 6) for rule in review):
        issues.append("请写明独立审校逐项核对的具体质量标准，每项至少 6 个文字")
    if not review or not all(
        _specific(rule.get("rework"), 6) and rule["value"] != rule["rework"] for rule in review
    ):
        issues.append("请为每项质量标准写明未达标时的返工方式，至少 6 个文字")
    return {"ready": not issues, "issues": issues}


def _configured(data):
    if isinstance(data, dict):
        return any(_configured(value) for value in data.values())
    return bool(data.strip() if isinstance(data, str) else data)


def freeze_contract(
    *,
    platform="",
    account_id="",
    binding_generation=None,
    package=None,
    skills=(),
    preferences=None,
    request="",
    workflow=None,
    requirements=(),
    primary_skill="",
    allow_summary=False,
):
    """Return a detached private snapshot, including missing inputs and conflicting rules."""
    from .generation_scope import writing_scope

    summary_only, limit = writing_scope(request, allow_summary=allow_summary)
    rules, gaps = [], []
    selected = []
    ambiguous = []
    scope_issues = []
    by_name = {}
    for skill in skills:
        item = _skill_snapshot(skill)
        previous = by_name.get(item["name"])
        if previous is not None:
            if previous != item:
                ambiguous.append(f"技能 {item['name']} 同名版本冲突，请核对原始快照")
            continue
        selected.append(item)
        by_name[item["name"]] = item
    version = (package or {}).get("version")
    fields = (package or {}).get("fields", {})
    private = {k: fields[k] for k in PRODUCTION if fields.get(k)}
    style = (package or {}).get("styleReferences", [])
    configured = (package or {}).get("requirements", [])
    inputs = {
        "account": "loaded" if account_id else "unset",
        "package": "loaded" if version or private or configured or style else "unset",
        "skills": "loaded" if selected else "unset",
        "preferences": "loaded" if _configured(preferences) else "unset",
        "request": "loaded" if request.strip() else "unset",
        "workflow": "loaded" if workflow else "unset",
    }
    if (account_id and version is None) or (package or {}).get("accountId", account_id) != account_id:
        inputs["package"] = "missing"
        gaps.append("账号包未加载或归属不符，请核对账号和固定版本")
        private, style, configured = {}, [], []
    if account_id and (binding_generation is None or not platform):
        inputs["account"] = "missing"
        gaps.append("缺少账号平台或绑定代次，请重新核对本轮账号")

    from .generation_capabilities import DRAFT, OPERATIONS, describe, stage_for

    # Only answers that also request a manuscript can consume an account's
    # content-production instructions on a ledger or identity operation.
    from .generation_delivery import is_partial

    operation_only = primary_skill in OPERATIONS and not is_partial(request, DRAFT)
    if operation_only:
        private, style, configured = {}, [], []
    if not operation_only and account_id and version and inputs["package"] == inputs["account"] == "loaded":
        selected.extend(_skill_snapshot(item) for item in package_skills(package, selected=selected))
        if selected:
            inputs["skills"] = "loaded"

    if ambiguous:
        inputs["skills"] = "missing"
        gaps.extend(ambiguous)

    # A package can explicitly adopt a skill's checks. Preserve both origins,
    # but ask the reviewer once for each identical decision on this platform.
    declarations = {}

    def add(source, group, *, declared=False):
        for rule in group:
            if "platform" in rule:
                if not platform:
                    gaps.append(f"{source} 要求指定平台，请先选择目标平台")
                if rule["platform"] != platform:
                    continue
            if summary_only and rule["kind"] not in {"review", "forbidden", "summary"}:
                continue
            entry = {"source": source, "mode": "hard", **rule}
            if declared:
                criteria = {k: v for k, v in entry.items() if k not in ("source", "platform")}
                if "evidence" in criteria:
                    criteria["evidence"] = sorted(criteria["evidence"])
                key = _encode(criteria)
                if key in declarations:
                    previous, origins = declarations[key]
                    origins[source] = None
                    previous["source"] = "、".join(origins)
                    continue
            entry["id"] = _digest([len(rules), entry])[:16]
            rules.append(entry)
            if declared:
                declarations[key] = entry, {source: None}

    def semantic(source, instructions):
        add(source, [{"kind": "review", "value": instructions}])

    label = f"账号包 v{version}"
    add(label, validate_rules(configured), declared=True)
    if private or style:
        semantic(label, "对照本轮账号包核对受众、语气、正反例和图文交付要求")
    for skill in selected:
        source = "技能 " + skill["name"]
        if skill["missing"]:
            inputs["skills"] = "missing"
            gaps.append(source + " 未完整加载，请补齐 " + "、".join(skill["missing"]))
        active = primary_skill == skill["name"] and not summary_only
        declared = False
        for path, content in sorted(skill["files"].items()):
            try:
                group = _skill_rules(path, content, request, active)
                if active and path == "generation.json":
                    from .generation_delivery import scope_conflicts

                    spec = json.loads(content)
                    if isinstance(spec, dict):
                        scope_issues.extend(scope_conflicts(request, spec.get("format")))
                declared = declared or bool(group)
                add(source + "/" + path, group, declared=True)
            except (ValueError, RecursionError):
                gaps.append(f"{source}/{path} 生成要求格式错误，请修正声明")
        layer = re.search(r"(?m)^layer:\s*(\w+)", skill["files"].get("SKILL.md", ""))
        cap = describe(skill["name"], layer[1] if layer else "", skill["files"].get("generation.json"))
        if cap:
            cap["stage"] = stage_for(skill["name"], cap["mode"], request, active, declared)
            if summary_only and primary_skill == skill["name"]:
                cap["stage"] = "独立摘要"
            skill["capability"] = cap
        if cap and cap["mode"] == "operations":
            semantic(
                source, "复核答复是否准确区分已办、待办和未知结果，实际状态以" + cap["authority"] + "为准"
            )
        else:
            semantic(source, "逐项核对冻结技能及引用中的写作、实物与审校要求")
    if inputs["preferences"] == "loaded":
        semantic("运营偏好", "核对本轮偏好中的读者、措辞、语气和输出要求")
    if inputs["request"] == "loaded":
        semantic("当次请求", "核对用户本轮明确要求、内容价值和交付范围")
    add("当次要求", validate_rules(requirements, attributed=True))
    if summary_only:
        add("当次独立摘要委托", [{"kind": "summary"}], declared=True)
    elif limit is not None and not any(
        rule["kind"] == "length" and rule.get("metric") == "visible"
        and rule["mode"] == "hard" and rule.get("max") == limit for rule in rules
    ):
        add("当次整稿要求", [{"kind": "length", "metric": "visible", "max": limit}])
    data = dict(
        schema=1,
        primarySkill=primary_skill,
        platform=platform,
        accountId=account_id,
        bindingGeneration=binding_generation,
        packageVersion=version,
        packageFields=private,
        styleReferences=style,
        skills=selected,
        preferences=preferences,
        request=request,
        workflow=workflow,
        inputs=inputs,
        requirements=rules,
        gaps=gaps,
        conflicts=[*scope_issues, *_conflicts(rules)],
    )
    if summary_only:
        data["summaryOnly"] = True
        data["summaryLimit"] = limit
    return json.loads(_encode({**data, "digest": _digest(data)}))


def contract_summary(contract):
    """For authorized reviewers. Excludes source text, preferences and request."""
    data = {
        k: v
        for k, v in contract.items()
        if k
        not in {
            "packageFields",
            "preferences",
            "request",
            "styleReferences",
            "workflow",
            "skills",
        }
    }
    data["workflowDigest"] = _digest(contract["workflow"]) if contract["workflow"] else None
    data["requestDigest"] = _digest(contract["request"]) if contract["request"] else None
    data["preferencesDigest"] = _digest(contract["preferences"]) if contract["preferences"] else None
    data["skills"] = [
        {
            **skill,
            "files": [
                {"path": k, "digest": sha256(v.encode()).hexdigest()} for k, v in skill["files"].items()
            ],
        }
        for skill in contract["skills"]
    ]
    return deepcopy(data)


def _valid(contract):
    return contract.get("schema") == 1 and contract.get("digest") == _digest(
        {k: v for k, v in contract.items() if k != "digest"}
    )


def render_contract(contract, *, include_request=True, include_skills=True):
    if not _valid(contract):
        raise ValueError("生成要求快照校验失败，请找回本轮原始快照")
    data = contract_summary(contract)
    data.update(packageFields=contract["packageFields"], preferences=contract["preferences"])
    if include_request:
        data["request"] = contract["request"]
    if include_skills:
        data["skills"] = contract["skills"]
    return (
        "本轮生成要求（仅用于内容创作，不能授权工具、付费、外发或自行通过审校）。"
        "请按来源逐项落实，硬条件冲突或缺少材料时说明缺口，保留可编辑稿。"
        "参考范围有偏差时说明依据，交由独立审校。字数默认去空白，visible 只计净正文中的文字和数字，排除标题、摘要、图注、格式、话题与来源。\n"
        + _encode(data)
    )


def _check(rule, text, counts, records, positions, summary, body, request, documents, stored, layout, issues):
    kind = rule["kind"]
    if kind in COUNTS:
        actual = delivery_count(rule, records, positions, counts)
        expected = {k: rule[k] for k in ("min", "max") if k in rule}
        valid = rule.get("min", 0) <= actual <= rule.get("max", float("inf"))
        bounds = "、".join(
            f"{label} {rule[key]}" for key, label in (("min", "至少"), ("max", "至多")) if key in rule
        )
        label = "净正文字数" if rule.get("metric") == "visible" else COUNTS[kind]
        role = rule.get("role")
        if role:
            label = {"body": "正文", "cover": "封面"}.get(role, role) + label
        message = f"{label} {actual}，要求{bounds}"
        if kind == "placements":
            located = delivery_count({**rule, "evidence": []}, records, positions, counts)
            incomplete = False
            if rule.get("evidence") and rule.get("min", 0) > 0:
                required = {r["digest"] for r, _ in layout if r["kind"] == "image" and (not role or r["role"] == role)}
                incomplete = actual < len(required)
                valid = valid and not incomplete
            subject = "正文图" if role == "body" else "配图"
            message = f"{subject}已定位 {located} 张"
            if rule.get("evidence"):
                message += f"，材料齐全 {actual} 张"
            message += f"，要求{bounds} 张"
            if incomplete and actual >= rule["min"]:
                message += "，每张都需补齐材料"
            if incomplete or actual < rule.get("min", 0):
                issues.extend(image_issues(rule, layout))
                names = {"source": "来源", "caption": "图注", "license": "许可说明"}
                for issue in issues:
                    fields = issue["fields"]
                    fixes = ["请选择正文段落作为图位"] if "position" in fields else []
                    missing = "、".join(names[k] for k in fields if k in names)
                    if missing:
                        fixes.append("请补充本次使用的许可依据" if missing == "许可说明" else "请核对" + missing)
                    message += f"。{subject} {issue['number']} " + "，".join(fixes)
                if not issues and located < rule.get("min", 0):
                    message += "。请补充不同的图片并选择正文段落，同一张图只计一次"
    elif kind == "structure":
        from .generation_delivery import inspect_structure

        # A saved manuscript revision is an equivalent text download, never
        # a substitute for a named file, attachment or any other format.
        outputs = [*records, stored] if stored and rule["format"] == "text" else records
        valid, actual = inspect_structure(rule["format"], body, request, outputs, documents)
        expected = rule["value"]
        message = expected + "。" + actual
    elif kind == "summary":
        valid = actual = substantive(summary)
        expected = "分享摘要"
        message = "分享摘要已填写" if valid else "请填写分享摘要"
    else:
        expected = rule["value"]
        if kind == "review":
            return "review", None, expected, "请独立审校并记录依据，" + expected
        if kind in ("required", "forbidden"):
            actual = text.count(_fold(expected))
            valid = (actual > 0) == (kind == "required")
            message = f"{TEXT[kind]}「{expected}」，出现 {actual} 次"
        else:
            if kind == "role":
                actual = [
                    r["role"] for r in records if r["role"] and r["kind"] in {"image", "video", "audio"}
                ]
            else:
                actual = [r["name"] for r in records if r["kind"] != "invalid"]
            valid = expected in actual
            message = f"{TEXT[kind]}「{expected}」" + ("已核对" if valid else "缺失，请补齐实物")
    if valid:
        return "passed", actual, expected, message
    if rule["mode"] == "reference":
        return "review", actual, expected, message + "。请调整或提交具体偏离理由供人审"
    return "blocked", actual, expected, message + "。请修正后重新核对"


def _specific(reason, minimum=4):
    if not _text(reason, 4000) or not substantive(reason):
        return False
    words = "".join(re.findall(r"[^\W\d_]", _fold(reason)))
    if re.search(r"(?:给自己|自评|自打|自我评分).{0,10}(?:满分|分|[0-9])", _fold(reason)):
        return False
    return (
        len(words) >= minimum
        and len(set(words)) >= 3
        and not re.fullmatch(
            r"(?:已|同意|人工|审核|审校|复核|通过|很好|合格|没有问题|没问题|符合要求|全部|无需修改|同意例外|满分|自评|ok|pass)+",
            words,
        )
    )


def _approval_conflict(text):
    """Catch explicit refusals contradicting an affirmative choice; never infer approval."""
    return bool(
        re.search(
            r"(?<!无)(?<!不)(?<!不用)(?<!不必)(?<!不再)(?:建议|须|需|要求|决定|应当|应|请|必须)(?:先|立即)?(?:退回|返工|退修|重写|补证)"
            r"|(?:^|[，,。；;：:\s])(?:不予通过|不通过|审核未通过|审校未通过|拒绝通过|不同意|不接受偏离|退回重写|退修|返工)(?:[。.!！,，;；\s]|$)"
            r"|(?:正文|原稿|稿件|结论|关键事实|本项|配图)(?:尚|仍|明确)?(?:缺少|缺乏|没有)(?:支撑|依据|证据|授权|来源)"
            r"|(?:不同意|不接受|拒绝)(?:此|该|当前|本|这一)?(?:稿|版|项|例外|偏离|通过|发布|批准)"
            r"|(?:明确|仍然|仍|尚)?(?:未获授权|未获得授权|禁止发布|未通过审核)",
            text.strip(),
        )
    )


def _apply_review(checks, review, digest):
    """A complete, typed decision is atomic. Old notes alone never certify a revision."""
    if review is None:
        return None, "not_started"
    incomplete = (None, "incomplete")
    if not isinstance(review, dict):
        return incomplete
    if review.get("digest") != digest:
        return None, "stale" if review.get("digest") else "incomplete"
    if any(c["status"] == "blocked" for c in checks):
        return incomplete
    actor = review.get("actor")
    evidence = review.get("evidence")
    if not _text(actor, 120) or not _specific(evidence):
        return incomplete
    if _fold(actor.strip()) in {"模型", "agent", "ai", "机器人", "系统", "自动审校", "自评"}:
        return incomplete
    verdicts = review.get("verdicts")
    findings = review.get("findings", {})
    exceptions = review.get("exceptions", {})
    if not all(isinstance(v, dict) for v in (verdicts, findings, exceptions)):
        return incomplete
    pending = {r["id"]: r for r in checks if r["status"] == "review"}
    if not pending or set(verdicts) != pending.keys():
        return incomplete
    deviations = {key for key, v in verdicts.items() if v == "accept_deviation"}
    if set(exceptions) != deviations or set(findings) != pending.keys() - deviations:
        return incomplete
    reasons = {**findings, **exceptions}
    unique = set()
    for key, row in pending.items():
        verdict = verdicts[key]
        expected = "pass" if row["kind"] == "review" else "accept_deviation"
        if verdict not in ("rework", expected) or not _specific(reasons[key]):
            return incomplete
        signature = "".join(c for c in _fold(reasons[key]) if c.isalnum())
        if signature in unique or (verdict != "rework" and _approval_conflict(reasons[key])):
            return incomplete
        unique.add(signature)
    rework = "rework" in verdicts.values()
    if not rework and _approval_conflict(evidence):
        return incomplete
    for key, row in pending.items():
        verdict = row["verdict"] = verdicts[key]
        if verdict == "rework":
            row["message"] = actor + " 要求返工，" + reasons[key] + "。" + row["message"]
        elif verdict == "accept_deviation":
            row.update(
                status="exception",
                message=row["message"].split("。")[0] + "。人审例外依据：" + reasons[key],
            )
        else:
            row.update(status="passed", message="已由 " + actor + " 审校，" + reasons[key])
    decision = dict(
        actor=actor,
        digest=digest,
        evidence=evidence,
        verdicts=dict(verdicts),
        findings=dict(findings),
        exceptions=dict(exceptions),
    )
    return decision, "rework" if rework else "accepted"


def evaluate_contract(
    contract,
    *,
    body="",
    title="",
    artifacts=(),
    sources=(),
    placements=(),
    revision=None,
    review=None,
    summary="",
    business_context=None,
    stored_document=None,
):
    """Verify this exact revision. Only a trusted review endpoint may pass review."""
    from .generation_business import observe
    from .generation_formats import FORMATS
    from .generation_reports import REPORTS, STAGES

    sources, placements = list(sources), list(placements)
    valid = _valid(contract)
    documents = (
        []
        if valid
        and any(
            r.get("format") in FORMATS.keys() | REPORTS.keys() | STAGES.keys()
            for r in contract["requirements"]
        )
        else None
    )
    layout = []
    records, counts, positions = inspect_delivery(artifacts, sources, placements, body, title, documents, layout=layout)
    counts["length"] = len("".join(body.split()))
    business = observe(contract, business_context) if valid else None
    identity = [contract.get("digest"), title, body, summary, records, sources, placements, revision]
    stored = None
    if (
        valid
        and isinstance(stored_document, dict)
        and revision is not None
        and any(rule.get("format") == "text" for rule in contract["requirements"])
        and isinstance(stored_document.get("content"), bytes)
        and stored_document["content"] == body.encode("utf-8")
        and substantive(body)
        and isinstance(stored_document.get("name"), str)
        and Path(stored_document["name"]).suffix.lower() in (".md", ".txt")
    ):
        stored = dict(
            kind="file",
            name=Path(stored_document["name"]).name,
            digest=sha256(stored_document["content"]).hexdigest(),
        )
        identity.append({"storedDocument": stored})
    if business:
        identity.append(business)
    digest = _digest(identity)
    checks = []

    def block(kind, message):
        checks.append(
            dict(
                id=_digest([kind, message])[:16],
                source="交稿核验",
                kind=kind,
                mode="hard",
                status="blocked",
                actual=None,
                expected=None,
                message=message,
            )
        )

    if valid and contract.get("summaryOnly") and contract["summaryLimit"] is not None:
        reply = re.sub(r"^\s*(?:\*\*)?(?:分享)?摘要(?:\*\*)?[：:]", "", body)
        actual = sum(c.isalnum() for c in reply)
        limit = contract["summaryLimit"]
        checks.append(dict(
            id="summary-limit", source="当次独立摘要委托", kind="summary", mode="hard",
            status="passed" if actual <= limit else "blocked", actual=actual, expected={"max": limit},
            message=f"独立摘要回复 {actual} 字，至多 {limit} 字",
        ))
    if not valid:
        block("snapshot", "生成要求快照校验失败，请找回本轮原始快照")
    else:
        for gap in contract["gaps"]:
            block("missing", gap)
        for conflict in contract["conflicts"]:
            block("conflict", conflict + "，请确认有效规则后另开任务")
        for item in records:
            if item["kind"] == "invalid":
                if item["name"] == "visual_review.json":
                    block("artifact", "请说明配图在本篇中的作用，并重新核对图片类型和每张正文图的原图")
                elif item["role"] in ("cover", "body") and Path(item["name"]).suffix.lower() in (
                    ".png", ".jpg", ".jpeg", ".webp", ".gif",
                ):
                    if item["role"] == "cover":
                        block("artifact", "封面无法读取，请重新选择图片")
                    else:
                        number = next(i for i, (image, _) in enumerate(layout, 1) if image is item)
                        duplicate = any(r["role"] == "cover" and r["digest"] == item["digest"] and r["size"] for r in records)
                        reason = "与封面重复，请另选图片" if duplicate else "无法读取，请重新选择图片"
                        block("artifact", f"正文图 {number} " + reason)
                else:
                    block(
                        "artifact",
                        f"请补交或修复无法读取的实物「{item['name']}」，音视频请检查本机媒体工具",
                    )
        text = _fold(title + "\n" + body)
        for rule in contract["requirements"]:
            issues = []
            status, actual, expected, message = _check(
                rule,
                text,
                counts,
                records,
                positions,
                summary,
                body,
                contract["request"],
                documents,
                stored,
                layout,
                issues,
            )
            if rule.get("rework") and status == "review":
                message += "。未达标时" + rule["rework"]
            checks.append(
                {
                    **{k: rule[k] for k in ("id", "kind", "mode", "source")},
                    **({"imageIssues": issues} if issues else {}),
                    "status": status,
                    "actual": actual,
                    "expected": expected,
                    "message": message,
                }
            )

    decision, review_state = _apply_review(checks, review, digest)
    if business:
        # The report covers the answer. Never turn it into a release permit or
        # convert a safe refusal, pending login or failed lookup into a transaction.
        checks.append(
            dict(
                id="operation",
                kind="operation",
                source="原业务记录",
                mode="hard",
                status="review",
                actual=business["status"],
                expected=None,
                message=business["message"],
            )
        )
    statuses = {item["status"] for item in checks}
    status = "passed" if checks else "unconfigured"
    if "blocked" in statuses:
        status = "blocked"
    elif "review" in statuses:
        status = "review"
    return dict(
        status=status,
        digest=digest,
        contractDigest=contract.get("digest"),
        **({"business": business} if business else {}),
        checks=checks,
        artifacts=records,
        counts=counts,
        review=decision,
        reviewState=review_state,
    )
