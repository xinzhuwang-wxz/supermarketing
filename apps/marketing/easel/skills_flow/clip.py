"""Account-scoped activation of one compiled, read-only local provider."""

import json
import math
import os
import re
import subprocess
from uuid import uuid4

from fastapi import HTTPException

from .. import asset_knowledge, asset_media, media_capabilities, sku_library
from ..capture_returns import inspect_media
from ..shared_objects import load_blob
from .graph import digest, ident, require
from .plugins import Plugin

KIND = "clip.quality"
GRAPH = {
    "nodes": [
        {"id": "start", "kind": "trigger", "position": {"x": 0, "y": 0}, "config": {}},
        {"id": "check", "kind": KIND, "position": {"x": 280, "y": 0}, "config": {}},
    ],
    "edges": [{"id": "next", "source": "start", "target": "check"}],
}


def provider(config):
    tools = media_capabilities.media_capabilities(os.environ)["tools"]
    if any(tool["state"] != "ready" for tool in tools.values()):
        raise ValueError("请在环境设置恢复 FFmpeg 与 ffprobe，再续接原任务")
    return {
        "tools": tools,
        "method": asset_media.MODEL,
        "service": "素材库 · 本机片段分析",
    }


def verify_asset(db, ctx, data):
    asset = sku_library.allow(db, data["assetId"], "research", ctx["accountId"])
    require(asset["mime"].startswith("video/"), "类型错误，请选择视频原件")
    require(
        asset["version"] == data["assetVersion"]
        and asset_knowledge.access_version(db, asset) == data["accessVersion"],
        "素材或授权已变化，请重新打开原件核对授权",
        403,
    )
    return asset


def measure(raw, start, end):
    info = asset_media.analyze(raw)
    require(info["kind"] == "video", "类型错误，请选择有视频轨的原件")
    require(end <= info["duration"] + 0.001, "结束时间超出视频时长，请缩短片段")
    # Input is immutable database content. Deny nested files and network protocols.
    args = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-protocol_whitelist",
        "pipe",
        "-format_whitelist",
        "mov,matroska,webm",
        "-i",
        "pipe:0",
        "-ss",
        str(start),
    ]
    frame = inspect_media(
        args
        + [
            "-frames:v",
            "1",
            "-vf",
            "scale=512:512:force_original_aspect_ratio=decrease",
            "-an",
            "-f",
            "image2pipe",
            "-c:v",
            "png",
            "pipe:1",
        ],
        raw,
        15,
    )
    metrics = asset_media.image_metrics(frame.stdout)
    volume = "无音轨"
    if info["audio"]:
        audio = inspect_media(
            args
            + ["-t", str(end - start), "-vn", "-af", "volumedetect", "-f", "null", "-"],
            raw,
            15,
        )
        result = re.search(rb"mean_volume: ([-.0-9]+) dB", audio.stderr)
        volume = result[1].decode() + " dB" if result else "未测得有效声音"
    return {
        "edgeContrast": metrics["edgeContrast"],
        "brightness": metrics["brightness"],
        "meanVolume": volume,
        "summary": asset_media.summarize(info),
    }


def run(ctx, data, config):
    require(ctx["accountId"], "请先选择经营账号", 403)
    require(
        ident(data.get("assetId"))
        and type(data.get("assetVersion")) is int
        and isinstance(data.get("accessVersion"), str),
        "请从素材标注页选择已授权的视频版本",
    )
    start, end = data.get("start"), data.get("end")
    require(
        all(type(t) in (float, int) and math.isfinite(t) for t in (start, end))
        and 0 <= start < end <= start + 30,
        "请输入有效起止秒数，每段最多 30 秒",
    )
    require(
        isinstance(data.get("purpose"), str)
        and 0 < len(data["purpose"].strip()) <= 100,
        "请填写 1–100 字用途检查项",
    )
    root = ctx["app"].OPERATING_ACCOUNTS.root
    with sku_library.connect(root) as db:
        asset = verify_asset(db, ctx, data)
        raw = load_blob(db, "blob", asset["digest"])
    ctx["guard"]()
    try:
        result = measure(raw, start, end)
    except (OSError, subprocess.SubprocessError):
        raise ValueError(
            "无法解码片段，请核对原件、时码与 FFmpeg，恢复后从运行记录重试"
        ) from None
    except HTTPException as exc:
        if exc.status_code >= 500:
            raise ValueError("媒体工具中断，请恢复本机 FFmpeg 后从原运行重试") from None
        raise
    ctx["guard"]()
    with sku_library.connect(root) as db:
        require(
            verify_asset(db, ctx, data)["digest"] == asset["digest"],
            "原件已更换，请重新读取",
            409,
        )
    return dict(
        result,
        assetId=data["assetId"],
        assetVersion=data["assetVersion"],
        assetDigest=asset["digest"],
        start=start,
        end=end,
        purpose=data["purpose"],
        work=ctx["runId"],
        review="请人工核对动作覆盖",
    )


def plugin():
    return Plugin(
        kind=KIND,
        label="片段质量检查",
        run=run,
        freeze=provider,
        inputs=["assetId", "assetVersion", "accessVersion", "start", "end", "purpose"],
        outputs=[
            "assetId",
            "assetVersion",
            "assetDigest",
            "start",
            "end",
            "purpose",
            "work",
            "edgeContrast",
            "brightness",
            "meanVolume",
            "summary",
            "review",
        ],
        permissions=["asset.research"],
    )


def state(db, key):
    row = db.execute(
        "SELECT body FROM objects WHERE account=? AND kind='extension' AND id=?",
        (key, KIND),
    ).fetchone()
    return json.loads(row[0]) if row else {"id": KIND, "active": False, "revision": 0}


def check(db, key, generation, pin=None):
    current = state(db, key)
    require(
        key and current["active"] and current["generation"] == generation,
        "片段质量检查已卸载或账号变更，请到素材标注页重新登记并启用流程",
        403,
    )
    require(
        digest(current["contract"]) == digest(plugin().declaration()),
        "片段检查合同已变化，请卸载后重新登记，或恢复原工具版本",
        409,
    )
    require(
        not pin or pin.get("installation") == current["installation"],
        "片段检查登记已更换，请核对后重新启用流程，原运行保留旧版本",
        409,
    )
    return current


def contains(snapshot):
    return any(
        pin["kind"] == KIND or ("subflow" in pin and contains(pin["subflow"]))
        for pin in snapshot["nodes"].values()
    )


def command(service, db, key, body, generation, locks):
    from .service import load, save

    require(
        key
        and type(body.get("generation")) is int
        and body["generation"] == generation,
        "经营账号或绑定已变化，请重新打开素材",
        403,
    )
    current = state(db, key)
    action = body["action"]
    declaration = service.plugins[KIND].declaration()
    if action == "registerClip":
        require(
            digest(body.get("contract")) == digest(declaration),
            "合同不兼容，请使用视频输入、技术测量输出及本机只读免费版本",
            409,
        )
        require(not current["active"], "已登记片段质量检查，请勿重复登记", 409)
    require(
        type(body.get("expected")) is int and body["expected"] == current["revision"],
        "登记已变化，请刷新核对",
        409,
    )
    if action == "trialClip":
        check(db, key, generation)
        fid = current.get("flowId")
        flow = load(db, key, "flow", fid) if fid else None
        if not flow or flow["draft"] != GRAPH:
            flow = service.command(
                db,
                key,
                {"action": "save", "name": "片段质量检查", "graph": GRAPH},
                "ui",
                generation,
                locks,
            )["flow"]
            current["flowId"] = flow["id"]
            save(db, key, "extension", current)
        return service.command(
            db,
            key,
            {
                "action": "trial",
                "flowId": flow["id"],
                "revision": flow["revision"],
                "requestId": body["requestId"],
                "inputs": body.get("inputs"),
            },
            "ui",
            generation,
            locks,
        )
    if action == "registerClip":
        current.update(
            active=True,
            contract=declaration,
            generation=generation,
            installation=uuid4().hex,
        )
    else:
        require(current["active"], "工具已经卸载", 409)
        rows = db.execute(
            "SELECT body FROM objects WHERE account=? AND kind='run' "
            "AND json_extract(body,'$.status') IN ('running','waiting','cancelled')",
            (key,),
        )
        for row in rows:
            job = json.loads(row[0])
            if contains(job["snapshot"]):
                require(
                    job["status"] == "cancelled",
                    f"请先完成或取消在途运行 {job['id']}",
                    409,
                )
                # A cancelled process may still be draining its last bounded decoder call.
                service.lock(locks, job["id"])
        current.update(active=False)
    current["revision"] += 1
    save(db, key, "extension", current)
    return {"clip": current}
