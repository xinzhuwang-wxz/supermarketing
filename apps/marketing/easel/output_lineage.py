"""Production receipts shared by library admission, editing and deletion."""

import json
import os
import re

from fastapi import HTTPException

from .media_ownership import path_key

ACTIONS = {
    "dialogue": ("录音整理包", ".zip"),
    "square": ("方形裁切", ".png"),
    "frame": ("视频截帧", ".png"),
    "clip": ("视频片段", ".mp4"),
    "audio": ("提取音频片段", ".wav"),
    "figure_card": ("论文图解", ".png"),
    "figure_video": ("论文讲解视频", ".mp4"),
    "page": ("论文原页", ".png"),
    "excerpt": ("提取页内文字", ".txt"),
    "edit": ("另存新稿", ".txt"),
    "script": ("提取文本底稿", ".txt"),
}


def folder(root):
    directory = root / "_media-production"
    if directory.is_symlink():
        raise HTTPException(503, "制作记录目录不可用")
    return directory


def records(root):
    try:
        for p in folder(root).glob("*.json"):
            if p.is_symlink():
                raise ValueError
            item = json.loads(p.read_text(encoding="utf8"))
            if item["id"] + ".json" != p.name or item["operation"] not in ACTIONS:
                raise ValueError
            for ref in (item["input"], item["output"]):
                if not isinstance(ref["path"], str) or not isinstance(
                    ref["sha256"], str
                ):
                    raise ValueError
            yield item
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, "制作记录损坏，请恢复项目记录后重试") from exc


def parent_reference(root, relative, request):
    """Look up input records for 续作-<operation> projects and -编辑稿 copies."""
    key = path_key(relative)
    project = key.split("/", 1)[0]
    generated = re.fullmatch("续作-[0-9a-f]{32}", project)
    if not generated and "-编辑稿" not in key:
        return None
    state = getattr(request, "state", None)
    lookup = getattr(state, "production_sources", None)
    if lookup is None:
        lookup = {path_key(row["output"]["path"]): row for row in records(root)}
        if state is not None:
            state.production_sources = lookup
    record = lookup.get(key)
    if generated and not record:
        raise HTTPException(403, "无法核对续作来源，请恢复制作记录")
    return record


def protect(root, relative):
    """Called inside the same media lock used to admit new references."""
    from .episode_desk import journals

    key = path_key(relative)
    for row in journals(root):
        if os.path.lexists(root / row["project"]) and any(
            path_key(name) == key or path_key(name).startswith(key + "/") for name in row["inputs"]
        ):
            raise HTTPException(409, "分集工程仍引用这份素材，请先核对成片。")
    for item in records(root):
        source = path_key(item["input"]["path"])
        if source == key or source.startswith(key + "/"):
            if os.path.lexists(root / item["output"]["path"]):
                raise HTTPException(
                    409, "该输入仍被后续制作引用，请先核对并移除派生文件。"
                )


def describe(key, owner, operation, params, source, original, target, result):
    return {
        "id": key,
        "owner": owner,
        "operation": operation,
        "label": ACTIONS[operation][0],
        "method": "本地制作 v1",
        "parameters": params,
        "input": {"path": source, "sha256": original},
        "output": {"path": target, "sha256": result},
    }
