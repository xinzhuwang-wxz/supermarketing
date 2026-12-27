"""Private, per-skill editorial preferences."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .file_lock import FileLock

FIELDS = ("targetAudience", "tone", "outputRequirements", "avoidPhrases")
MAX_LENGTH = 2000
SKILL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*\Z")


def preference_outputs(directory, outputs, account_id, generation):
    """Keep the original local preferences separate from each binding (including generation zero)."""
    if not account_id and generation is None:
        return outputs
    if (not account_id or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", account_id)
            or type(generation) is not int or generation < 0
            or directory.get(account_id)["bindingGeneration"] != generation):
        raise ValueError("账号或绑定已变化，请切回原账号并重新核对")
    operations = directory.root.resolve()
    scope = operations / "account-preferences" / account_id / str(generation)
    folder = scope / "_system" / "skill-preferences"
    if folder.resolve() != folder:
        raise ValueError("账号偏好目录无效")
    # Before release, isolated trials used this one subdirectory of the nonportable
    # binding. Never traverse the binding, copy arbitrary files or replace a later edit.
    previous = operations / "bindings" / account_id / str(generation)
    legacy = previous / "_system" / "skill-preferences"
    if legacy.resolve() == legacy and legacy.is_dir():
        for source in legacy.glob("*.json"):
            skill = source.stem
            if (not SKILL_NAME.fullmatch(skill) or (folder / source.name).exists()
                    or source.is_symlink() or not source.is_file() or source.stat().st_nlink != 1):
                continue
            values = read_preferences(operations, skill, outputs=previous)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            with FileLock(folder / f".{skill}.lock"):
                if not os.path.lexists(folder / source.name):
                    _replace_preferences(folder, skill, values)
    return scope


def read_preferences(root: Path, skill: str, *, outputs: Path | None = None) -> dict[str, str]:
    if not SKILL_NAME.fullmatch(skill):
        raise ValueError("技能名称无效")
    path = (outputs or root / "outputs") / "_system" / "skill-preferences" / f"{skill}.json"
    if path.is_symlink():
        raise ValueError("技能偏好文件无效")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {field: "" for field in FIELDS}
    if not isinstance(data, dict) or set(data) != set(FIELDS) or any(
        not isinstance(data[field], str) or len(data[field]) > MAX_LENGTH for field in FIELDS
    ):
        raise ValueError("技能偏好数据无效")
    return data


def write_preferences(
    root: Path, skill: str, data: dict[str, str], *,
    outputs: Path | None = None, base: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Serialize the read/merge/replace. Conflicts return the unmodified current snapshot."""
    if not SKILL_NAME.fullmatch(skill):
        raise ValueError("技能名称无效")
    for snapshot in (data,) if base is None else (data, base):
        if set(snapshot) != set(FIELDS) or any(
            not isinstance(snapshot[field], str) or len(snapshot[field]) > MAX_LENGTH for field in FIELDS
        ):
            raise ValueError("技能偏好数据无效")
    directory = (outputs or root / "outputs") / "_system" / "skill-preferences"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock(directory / f".{skill}.lock"):
        current = read_preferences(root, skill, outputs=outputs)
        if base is not None:
            conflicts = [
                key for key in FIELDS
                if data[key] != base[key] and current[key] != base[key] and data[key] != current[key]
            ]
            if conflicts:
                return current, conflicts
            data = {
                key: current[key] if data[key] == base[key] else data[key]
                for key in FIELDS
            }
        if data != current or not (directory / f"{skill}.json").exists():
            _replace_preferences(directory, skill, data)
        return data, []


def _replace_preferences(directory: Path, skill: str, data: dict[str, str]) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
            temporary = file.name
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, directory / f"{skill}.json")
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def selected_skill(prompt: str) -> str | None:
    # Examples in a saved profile cannot choose another skill's preferences.
    if prompt.startswith("我当前使用的画像是「") and "【本轮已选画像的已保存资料】" in prompt:
        prompt = prompt.rpartition("【已选画像资料结束】")[2]
    match = re.search(r"请执行\s+/([a-zA-Z0-9][a-zA-Z0-9_-]*)(?=[\s，,:：。]|$)", prompt)
    return match.group(1) if match else None


def preference_catalog(root: Path, skills_dir: Path, *, outputs: Path | None = None) -> dict[str, dict[str, str]]:
    """Load configured preferences for installed skills with a bounded prompt size."""
    directory = (outputs or root / "outputs") / "_system" / "skill-preferences"
    if not directory.exists():
        return {}
    catalog = {}
    for path in sorted(directory.glob("*.json")):
        skill = path.stem
        if not SKILL_NAME.fullmatch(skill) or not (skills_dir / skill / "SKILL.md").is_file():
            continue
        values = {key: value for key, value in read_preferences(root, skill, outputs=outputs).items() if value}
        if values:
            catalog[skill] = values
            if len(catalog) > 128 or len(json.dumps(catalog, ensure_ascii=False)) > 64000:
                raise ValueError("技能偏好总量超出限制")
    return catalog
