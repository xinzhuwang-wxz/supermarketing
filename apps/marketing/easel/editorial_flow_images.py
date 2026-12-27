"""Resolve editor-selected production originals by their current account/version, never by file path."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException
from PIL import Image

from .dispatch_authority import readonly
from .editorial_flow_runtime import require
from .editorial_image_evidence import checked_image
from .flow_skills import source


def original(ctx, story, ref, inspect):
    require(ctx.get("source") == "ui" and ref.get("role") == "body", "请由本账号的编辑选择正文图")
    try:
        with readonly(ctx["app"].OPERATING_ACCOUNTS.root / "sku-library.sqlite3") as db:
            require(db is not None, "本机素材库不可用，请核对原件")
            db.execute("BEGIN")
            asset, raw = source(db, ctx, ref)
            require(asset["digest"] == sha256(raw).hexdigest(), "核对失败，请恢复原始素材")
            require(asset["source"].strip(), "请在内容库核对图片来源")
            purpose = ref.get("purpose")
            require(purpose in ("evidence", "illustration"), "请选择实证图或示意图")
            if purpose == "evidence":
                require(
                    any(s["url"] == asset["source"] for s in story["sources"]), "证据图原链未关联本篇来源"
                )
            suffix = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[asset["mime"]]
            with Image.open(BytesIO(raw)) as image:
                require(not getattr(image, "is_animated", False), "请选择静态原图")
                image.verify()
            path = Path("editorial-images") / (asset["digest"] + "." + suffix)
            meta = dict(
                role="body",
                source=asset["source"],
                license="内容库授权制作 · " + asset["name"],
                purpose=purpose,
                sha256=asset["digest"],
                caption=ref.get("caption", ""),
                after=ref.get("after"),
                assetId=asset["id"],
                assetVersion=asset["version"],
            )
            if inspect:
                meta["content"] = raw
            else:
                destination = ctx["app"].OUTPUTS_DIR / path
                require(not destination.is_symlink() and not destination.parent.is_symlink(), "图片路径无效")
                destination.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with destination.open("xb") as file:
                        file.write(raw)
                except FileExistsError:
                    require(destination.read_bytes() == raw, "图片原件已改变")
            return path.as_posix(), meta
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc


def _waiting(service, account, args, *, read_only=False):
    from .editorial_flow_revision import _owned, _find
    from .editorial_flow_feeds import verify_source
    from . import editorial_flow_requirements as rules
    from .skills_flow.service import load
    from .skills_flow.graph import require as authorized

    run_id, wait_id, base = args
    generation = service.account(account)
    with readonly(service.root / "skills-flow.sqlite3") as db:
        authorized(db is not None, "找不到本机运行记录", 409)
        run = load(db, account, "run", run_id)
    authorized(
        account
        and run["accountId"] == account
        and run["id"] == run_id
        and wait_id
        and run["bindingGeneration"] == generation
        and run.get("waitId") == wait_id
        and run["status"] == "waiting"
        and run["source"] in ("ui", "schedule")
        and not run["trial"],
        "请回到本版图文核对页面",
        403,
    )
    step = next((s for s in run["steps"] if s.get("waitId") == wait_id), None)
    authorized(
        step
        and step["status"] == "waiting"
        and step["flowId"] == run["flowId"] == run["snapshot"]["flowId"]
        and step["version"] == run["version"] == run["snapshot"]["version"]
        and run["snapshot"]["nodes"][step["nodeId"]]["kind"] == "human",
        "原稿等待记录已变化，请刷新",
        409,
    )
    ctx = dict(
        app=service.app,
        accountId=account,
        bindingGeneration=generation,
        flowId=step["flowId"],
        runId=run_id,
        version=step["version"],
        source=run["source"],
        trial=False,
    )
    packet = _owned(ctx, step["inputs"], returned_preview=read_only)
    row = _find(packet, base)
    config = packet["config"]
    report = row.get("generationReport") or {}
    authorized(
        report and report.get("contractDigest") == rules.frozen(ctx, config)["digest"],
        "本版交稿要求与原记录不符",
        409,
    )
    story, draft = row["story"], row["draft"]
    for entry in story["sources"]:
        verify_source(ctx, entry)
    references = [draft.get("titleRefs"), *draft.get("refs", [])]
    authorized(
        len(references) == len(draft["paragraphs"]) + 1
        and all(
            group
            and all(
                type(i) is int and 0 <= i < len(story["sources"]) and not story["sources"][i].get("withdrawn")
                for i in group
            )
            for group in references
        )
        and row.get("sourceFooter")
        == rules.article(story, draft, config)[len("\n\n".join(draft["paragraphs"])) :].strip(),
        "稿件引用已变化，请核对原始材料",
        409,
    )
    return ctx, row, config


def check(service, account, data):
    from contextlib import ExitStack
    from .editorial_flow_requirements import editor_check
    from .recovery_fence import running_writer
    from .skills_flow.graph import bounded, ident, require as authorized

    bounded(data)
    authorized(set(data) <= {"runId", "waitId", "baseDigest", "review"}, "请仅提交本版审校字段")
    decision = data.get("review")
    read_only = decision is None
    args = (data.get("runId"), data.get("waitId"), data.get("baseDigest"))
    authorized(ident(args[0]) and account, "请选择原始运行与经营账号", 403)
    with ExitStack() as locks:
        if not read_only:
            locks.enter_context(running_writer(service.root))
            service.lock(locks, args[0])
        ctx, row, config = _waiting(service, account, args, read_only=read_only)
        authorized(
            read_only or row["history"][-1]["review"].get("passed") is True,
            "退修稿请修改并通过独审后再核对",
            409,
        )
        if not read_only:
            return editor_check(ctx, row, config, decision)
        result = editor_check(ctx, row, config)
        # No new authority is granted by the first check. Revalidate after reading large originals.
        _waiting(service, account, args, read_only=True)
        return result


def preview(service, account, args):
    from .editorial_flow_delivery import _media
    from .skills_flow.graph import require as authorized

    ctx, row, _ = _waiting(service, account, args[:3], read_only=True)
    checksum = args[3]
    verified = [r for r in row.get("verifiedImages", []) if r["sha256"] == checksum]
    authorized(
        len(verified) == 1
        and any(
            a["kind"] == "image" and a["role"] == "body" and a["digest"] == checksum
            for a in row["generationReport"].get("artifacts", [])
        ),
        "请核对本篇正文图",
        403,
    )
    writer=service.drafts()
    writer.check_outputs()
    media = _media(ctx, row["story"], row["draft"], inspect=True)

    def recheck():
        _waiting(service, account, args[:3], read_only=True)
        writer.check_outputs()

    try:
        return checked_image(writer.outputs, row["draft"], verified[0], media, recheck)
    except (ValueError,OSError) as exc:
        raise HTTPException(409,"图位、原件或授权已变化，请核对原图") from exc
