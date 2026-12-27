"""Discover local data-only editorial plugins. No import-time I/O or executable hooks."""

from collections import Counter
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / "skills/editorial"
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
_FIELDS = {"id", "name", "version", "skills", "source", "platform", "format", "adapter"}
_MAX_BYTES = 16384


def _identifier(value):
    from .skills_flow.graph import SECRET_VALUE

    return isinstance(value, str) and _ID.fullmatch(value) and not SECRET_VALUE.search(value)


def _label(value):
    from .skills_flow.graph import SECRET_VALUE

    return (
        isinstance(value, str)
        and 0 < len(value) <= 80
        and value.isprintable()
        and value == value.strip()
        and not SECRET_VALUE.search(value)
    )


def _skills(names):
    return (
        isinstance(names, list)
        and 1 <= len(names) <= 32
        and all(_identifier(name) for name in names)
        and len(set(names)) == len(names)
    )


def _local(file):
    return (
        not ROOT.parent.is_symlink()
        and not ROOT.is_symlink()
        and not file.parent.is_symlink()
        and (not file.is_symlink() and file.is_file())
    )


def load_skills(selected):
    """Use the exact ordered skill names of an already selected declaration."""
    from .generation_contract import load_skill

    if not _skills(selected.get("skills")):
        raise ValueError("采编技能标识无效")
    result = []
    for name in selected["skills"]:
        directory = ROOT / name
        if not _local(directory / "SKILL.md"):
            raise ValueError("采编技能未安装或路径无效")
        skill = load_skill(directory)
        if skill["missing"]:
            raise ValueError("采编技能不完整，请恢复本版安装")
        result.append(skill)
    return result


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _read(file):
    if not _local(file):
        raise ValueError
    with file.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError
    row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(row, dict):
        raise ValueError
    return row


def _issue(row):
    if (
        not _FIELDS <= row.keys() <= _FIELDS | {"order"}
        or not all(_identifier(row[k]) for k in ("id", "platform", "format", "adapter"))
        or not _label(row["name"])
        or not _label(row["source"])
        or not _skills(row["skills"])
        or type(row["version"]) is not int
        or not 1 <= row["version"] <= 2**31 - 1
        or type(row.get("order", 100)) is not int
    ):
        return "采编插件声明无效"
    if row["adapter"] not in ("article", "brief"):
        return "不支持该采编执行适配器"
    if any(not _local(ROOT / name / "SKILL.md") for name in row["skills"]):
        return "采编技能未安装或路径无效"
    return ""


def _route(row):
    parts = tuple(row.get(k) for k in ("source", "platform", "format"))
    return parts if all(_label(part) for part in parts) else None


def _discover(*, platform=None):
    folder = ROOT / "profiles"
    issues, entries = [], []
    try:
        if ROOT.parent.is_symlink() or ROOT.is_symlink() or folder.is_symlink():
            raise ValueError
        files = sorted(p for p in folder.iterdir() if p.suffix == ".json")
    except (OSError, ValueError):
        return {}, {}, ["采编插件目录未安装或不可用"]
    for index, file in enumerate(files, 1):
        try:
            row = _read(file)
            entries.append((row, _issue(row)))
        except (OSError, ValueError, RecursionError):
            issues.append(f"第 {index} 份采编声明无法读取，请检查 JSON 和路径")
    # Reserve ambiguous routes even if one candidate has an unavailable adapter or skill.
    ids = Counter(r["id"] for r, _ in entries if _identifier(r.get("id")))
    routes = Counter(_route(r) for r, _ in entries)
    found, blocked = {}, {}
    for row, issue in entries:
        key, route = row.get("id"), _route(row)
        if (_identifier(key) and ids[key] > 1) or (route and routes[route] > 1):
            issue = "采编插件标识或来稿来源冲突"
        if issue:
            message = f"{key} · {issue}" if _identifier(key) else issue
            if platform is None or not route or route[1] == platform:
                issues.append(message)
            if route:
                blocked[route] = message
        else:
            found[key] = row
    ordered = sorted(found.items(), key=lambda item: (item[1].get("order", 100), item[0]))
    return dict(ordered), blocked, issues or ([] if files else ["未安装采编插件"])


def profiles():
    return _discover()[0]


def profile(method):
    found, _, issues = _discover()
    if not _identifier(method) or method not in found:
        raise ValueError(
            next((msg for msg in issues if msg.startswith(f"{method} · ")), "采编插件未安装或不可用")
        )
    return found[method]


def intake_profile(source, platform, format):
    """An omitted platform can be inferred only from a single unambiguous match."""
    found, blocked, _ = _discover()

    def matches(route):
        origin, target, kind = route
        return source == origin and (not platform or platform == target) and format == kind

    for route, issue in blocked.items():
        if matches(route):
            raise ValueError(issue)
    choices = [row for row in found.values() if matches(_route(row))]
    if len(choices) > 1:
        raise ValueError("采编来稿匹配多个平台，请指定平台")
    return choices[0] if choices else None


def _public(row):
    from .editorial_flow_requirements import release

    try:
        from .generation_contract import freeze_contract

        skills = load_skills(row)
        contract = freeze_contract(platform=row["platform"], skills=skills)
        if contract["gaps"] or contract["conflicts"]:
            raise ValueError
        return dict(row, release=release(row["id"], selected=row, skills=skills))
    except (OSError, ValueError, RuntimeError):
        return dict(row, unavailable=True, error="采编技能不完整，请恢复本版安装")


def catalog(service, account, _):
    from .skills_flow.graph import require

    require(account, "请先选择经营账号", 403)
    generation = service.account(account)
    current = service.accounts.get(account)
    require(current["bindingGeneration"] == generation, "经营账号绑定已变化，请刷新", 403)
    platform = current["platform"]
    found, _, issues = _discover(platform=platform)
    available = []
    for row in found.values():
        if row["platform"] != platform:
            continue
        item = _public(row)
        if item.get("unavailable"):
            issues.append(f"{row['id']} · {item['error']}")
        else:
            available.append(item)
    return dict(
        accountId=account,
        bindingGeneration=generation,
        platform=platform,
        profiles=available,
        diagnostics=issues,
    )
