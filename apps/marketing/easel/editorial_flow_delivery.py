"""Local draft handoff, source-aware artwork checks and recovery of committed writes."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from .creative_render import FONT
from . import editorial_flow_requirements as delivery_rules
from .editorial_flow_chart import chart_source
from .editorial_flow_recheck import DeliveryCheck
from .editorial_receipts import readers
from .editorial_flow_runtime import archive, digest, home, owner, policy, require
from .file_lock import FileLock
from .harnesses.store import read_json, write_json
from .manual_publish import resolve_media
from .manuscript_assessment import article_layout
from .manuscript_drafts import DraftWriter, Original, Variant


def _chart(outputs, chart, sources, *, inspect=False):
    """Render a small proportional bar chart from cited counts, preserving the denominator."""
    from .manuscript_video import _FONT

    source = chart_source(chart, sources)
    points = chart["points"]
    denominator = chart["denominator"]
    unit = chart["unit"]
    font = ImageFont.truetype(_FONT or str(FONT), 32)
    image = Image.new("RGB", (960, 100 + 65 * len(points)), "#fafafa")
    draw = ImageDraw.Draw(image)
    heading = f"{chart['period']}  ·  共 {denominator}{unit}"
    if any(mark in str(source.get("title", "")) + source["text"] for mark in ("合成数据", "模拟数据")):
        heading += "  ·  模拟数据"
    heading_font = font.font_variant(size=min(32, int(32 * 876 / font.getlength(heading))))
    draw.text((42, 41), heading, fill="#152f3c", font=heading_font, anchor="lm")
    labels = [p["label"] for p in points]
    if max(font.getlength(label) for label in labels) > 260:
        labels = [str(i + 1) for i in range(len(points))]
    start = round(max(font.getlength(label) for label in labels)) + 74
    end = 894 - round(font.getlength(str(denominator) + unit))
    captions = []
    for i, point in enumerate(points):
        value = point["value"]
        y = 80 + 65 * i
        draw.text((42, y + 13), labels[i], fill="#152f3c", font=font, anchor="lm")
        draw.rectangle((start, y, end, y + 26), fill="#e0eaee")
        if value:
            width = max(1, round(value / denominator * (end - start + 1)))
            draw.rectangle((start, y, start + width - 1, y + 26), fill="#145978")
        draw.text((918, y + 13), f"{value}{unit}", fill="#152f3c", font=font, anchor="rm")
        index = f"{labels[i]}. " if labels[i] != point["label"] else ""
        captions.append(f"{index}{point['label']} {value}{unit}")
    raw = BytesIO()
    image.save(raw, format="PNG")
    data = raw.getvalue()
    checksum = sha256(data).hexdigest()
    path = outputs / "editorial-charts" / (checksum + ".png")
    require(not path.parent.is_symlink() and not path.is_symlink(), "图表路径无效")
    if not inspect:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as dest:
                dest.write(data)
        except FileExistsError:
            require(path.read_bytes() == data, "图表原件已改变")
    return path.relative_to(outputs).as_posix(), dict(
        role="body",
        purpose="chart",
        sha256=checksum,
        caption=f"{chart['period']}，基数 {denominator}{chart['unit']}。" + "，".join(captions),
        source=source["url"],
        after=chart.get("after", 1),
        license="原始数据制图",
        data=chart,
        **({"content": data} if inspect else {}),
    )


def _media(ctx, story, draft, *, inspect=False):
    outputs = ctx["app"].OUTPUTS_DIR
    allowed = policy(ctx).get("media", {})
    rows = []
    pending = []
    for ref in story.get("images", []):
        if ref.get("assetId"):
            from .editorial_flow_images import original

            rows.append(original(ctx, story, ref, inspect))
            continue
        grant = allowed.get(ref.get("id"))
        require(grant and grant.get("license") and grant.get("enabled") is True, "图片授权失效，请重新核对")
        purpose = grant.get("purpose")
        require(purpose in {"evidence", "illustration"} and grant.get("source"), "请说明图片来源与用途")
        if purpose == "evidence":
            require(any(s["url"] == grant["source"] for s in story["sources"]), "证据图未关联本篇出处")
        if grant.get("operationId"):
            require(
                purpose == "illustration" and grant.get("method") in {"ark-seedream", "deepseek-svg"},
                "生成图片只能作为有标记的示意图",
            )
            scope = dict(
                accountId=ctx["accountId"],
                platform="wechat-oa",
                method=grant["method"],
                subjectId=grant["subjectId"],
                revision=grant["revision"],
            )
            result = readers(ctx["app"]).illustration(
                ctx["app"].OPERATING_ACCOUNTS, outputs, scope, grant["operationId"]
            )
            if result is None:
                pending.append(
                    dict(id=ref["id"], role=grant["role"], method=grant["method"], state="pending")
                )
                continue
            require(
                result["media"] == [grant["path"]] and result["method"] == grant["method"],
                "制图回执与授权原件不一致",
            )
        (file,) = resolve_media(outputs, [grant["path"]])
        require(sha256(file.read_bytes()).hexdigest() == grant["sha256"], "图片原件变化，请重新核对")
        role = ref.get("role")
        require(role in {"cover", "body"} and role == grant["role"], "图片用途与授权不符")
        with Image.open(file) as image:
            if role == "cover":
                require(image.width * 800 == image.height * 1880, "封面需要公众号横版裁切")
            image.verify()
        rows.append(
            (
                grant["path"],
                dict(
                    role=role,
                    source=grant["source"],
                    license=grant["license"],
                    purpose=purpose,
                    sha256=grant["sha256"],
                    after=ref.get("after") if inspect else ref.get("after", 1),
                    caption=ref.get("caption", ""),
                ),
            )
        )
    if story.get("chart"):
        rows.append(_chart(outputs, story["chart"], story["sources"], inspect=inspect))
    rows.sort(key=lambda pair: pair[1]["role"] != "cover")
    require(
        sum(meta["role"] == "cover" for _, meta in rows) <= 1
        and len({path for path, _ in rows}) == len(rows),
        "封面或正文图片重复",
    )
    return [p for p, _ in rows], [meta for _, meta in rows], pending


def _save(ctx, store, writer: DraftWriter, row, config):
    story, draft = row["story"], row["draft"]
    require(row["reviewDigest"] == digest([story, draft]), "稿件已改变，请重新独审")
    from .editorial_flow_facts import check_draft

    require(not check_draft(story, draft), "稿件证据已变化，请重新核验和独审")
    review = row["history"][-1]
    require(
        review["draft"] == draft
        and review["review"]["passed"] is True
        and not review["review"].get("issues"),
        "最后审校与写入稿件不符，请重新审校",
    )
    certificate = delivery_rules.handoff(ctx, row, config)
    media, credits, pending = _media(ctx, story, draft)
    trace = dict(
        owner(ctx),
        runId=ctx["runId"],
        actionId=ctx["actionId"],
        platform="wechat-oa",
        flowVersion=ctx["version"],
        event=story["event"],
        evidence=story["evidence"],
    )
    source_id = digest([owner(ctx), story["event"]])
    metadata = dict(
        trace,
        autoNotify=False,
        column=config["column"],
        genre=story.get("genre") or config["column"],
        method=config["method"],
        snapshot=config["snapshot"],
        preferenceRevision=config["preferenceRevision"],
        model=config["model"],
        images=credits,
        sources=story["sources"],
        refs=draft["refs"],
        titleRefs=draft["titleRefs"],
        sourceNotes=draft.get("sourceNotes", []),
        summary=draft.get("summary", ""),
        visual_review=draft.get("visual_review"),
        imagePlan=draft.get("imagePlan", []),
        columnReviewDigest=certificate["report"]["digest"] if certificate else None,
        editorialLabels=draft.get("labels", []),
        reviewHistory=[
            dict(
                entry,
                review={
                    k: v
                    for k, v in entry["review"].items()
                    if k not in {"generationReport", "generationContract", "verifiedImages"}
                },
            )
            for entry in row["history"]
        ],
        reviewDigest=row["reviewDigest"],
        pendingImages=pending,
        noImageReason=draft.get("noImageReason")
        or ("正文示意图原请求待核对" if any(x["role"] == "body" for x in pending) else ""),
        coverState="pending" if any(x["role"] == "cover" for x in pending) else "missing",
        priorVersions=story["previous"],
    )
    cover = bool(credits and credits[0]["role"] == "cover")
    if cover:
        metadata["coverState"] = "ready"
    content = dict(title=draft["title"], body=delivery_rules.article(story, draft, config), media=media)
    original = writer.normalize(
        Original(
            **content,
            source="Skills Flow",
            sourceId=source_id,
            sourceVersion=story["evidence"],
            metadata=metadata,
        )
    )
    require(all(original[k] == content[k] for k in ("title", "body")), "入库文字发生变化，请重新独审")
    variant = writer.normalize(
        Variant(
            **content,
            platform="wechat-oa",
            accountId=ctx["accountId"],
            tags=draft.get("tags", ""),
            mode="original",
            format="article",
            coverMissing=not cover,
        )
    )
    require(
        original["mediaHashes"] == [c["sha256"] for c in credits] == variant["mediaHashes"],
        "图片摘要不一致",
    )
    variant["placements"], variant["captions"] = article_layout(original, variant)
    variant["editorialGeneration"] = ctx["bindingGeneration"]
    if config.get("generationProfile"):
        original["generationContract"] = variant["generationContract"] = delivery_rules.frozen(ctx, config)
        original["generationEvidence"] = delivery_rules.evidence(draft, credits)
        if certificate:
            original["generationDecisions"] = [certificate]
        variant["summary"] = metadata["summary"]
        report = writer.assess(original, variant, writer.outputs)
        require(report["status"] != "blocked", "图文交付物已发生变化，请核对最新稿件再复审")
        original["generationReport"] = variant["generationReport"] = report

    def guard():
        ctx["guard"]()
        current = policy(ctx)
        if archive(ctx, config):
            require(config["model"] in current.get("models", []), "采编模型授权已撤销")

    result = writer.commit_initial(
        store, original, variant, dict(trace, requestId="editorial-" + digest(trace)), guard
    )
    return dict(
        manuscriptId=result["id"],
        variantId=result["variants"][0]["id"],
        event=story["event"],
        evidence=story["evidence"],
        actionId=ctx["actionId"],
        runId=ctx["runId"],
        sources=story["sources"],
        reviewDigest=row["reviewDigest"],
        bodyImages=len(credits) - int(cover),
        cover=cover,
        coverState=metadata["coverState"],
        pendingImages=pending,
    )


def _receipt(store, record, ctx):
    item = store.get(record["manuscriptId"])
    receipt = item.get("creationReceipt", {})
    require(
        item["source"] == "Skills Flow"
        and all(receipt.get(k) == v for k, v in owner(ctx).items())
        and all(receipt.get(k) == record[k] for k in ("event", "evidence", "actionId", "runId"))
        and item["sourceId"] == digest([owner(ctx), record["event"]])
        and item["sourceVersion"] == record["evidence"]
        and item["metadata"]["reviewDigest"] == record["reviewDigest"],
        "稿库记录归属或版本不符",
    )
    variant = next((v for v in item["variants"] if v["id"] == record["variantId"]), None)
    require(
        variant
        and variant["accountId"] == ctx["accountId"]
        and variant["platform"] == receipt.get("platform") == "wechat-oa"
        and variant.get("editorialGeneration") == ctx["bindingGeneration"],
        "稿件平台版本归属变化，请复核",
    )
    return dict(
        {k: v for k, v in record.items() if k != "sources"},
        revision=variant["revision"],
        status=variant["status"],
        reused=record["actionId"] != ctx["actionId"],
        notification=readers(ctx["app"]).notification(item["id"]),
        link="#/manuscripts/" + item["id"] + "/" + variant["id"],
    )


def deliver(ctx, inputs, config):
    if ctx["trial"]:
        return dict(inputs, preview=True, created=0, reused=0, receipts=[])
    from .flow_schedule import shared_refresh

    require(callable(ctx.get("editorial_writer")), "当前节点没有采编稿库写入权限")
    writer = ctx["editorial_writer"]()
    require(
        writer.accounts is ctx["app"].OPERATING_ACCOUNTS and writer.outputs == ctx["app"].OUTPUTS_DIR,
        "稿库与采编工作区不一致，请核对原运行",
    )
    writer.require_account("wechat-oa", ctx["accountId"], ctx["bindingGeneration"])
    store = writer.store()
    path = home(ctx) / "delivery.json"
    receipts = []
    with FileLock(path.with_suffix(".lock")), store.media_lock():
        ledger = read_json(path)
        events = ledger.setdefault("events", {})
        gaps = list(inputs["gaps"])
        returned = list(inputs["returned"])
        for held in inputs.get("needsRevision", []):
            returned.append(
                dict(
                    event=held["story"]["event"],
                    story={k: v for k, v in held["story"].items() if k not in {"previous", "lineup", "manualDraft"}},
                    history=held["history"],
                    reason=held["history"][-1]["review"]["reason"],
                )
            )
        qualified = inputs["qualified"]
        zero_reason = inputs["zeroReason"]
        checks = DeliveryCheck(ledger.get("rounds", {}), inputs, shared_refresh(ctx))

        def stale(story, versions, old):
            problem = checks.problem(story, versions, old)
            if not problem:
                return False
            reason = {
                "correction": "来源撤回或更正",
                "superseded": "事件已有后续版本",
                "coverage": "后续查新未覆盖本篇来源",
                "changed": "后续查新发现原文变化",
            }[problem] + "，请重新核验并独审"
            entry = dict(event=story["event"], evidence=story["evidence"], reason=reason, recheck=problem)
            if old:
                entry["targets"] = [old["manuscriptId"]]
            gaps.append(entry)
            returned.append(entry)
            return True

        for ref in inputs.get("reuse", []):
            versions = events.get(ref["event"], {}).get("versions", [])
            require(ref in versions, "稿库记录归属或版本不符")
            if not stale(ref, versions, ref):
                receipts.append(_receipt(store, ref, ctx))
        for row in inputs["approved"]:
            ctx["guard"]()
            policy(ctx)
            archive(ctx, config)
            story = row["story"]
            versions = events.get(story["event"], {}).get("versions", [])
            old = next((r for r in versions if r["evidence"] == story["evidence"]), None)
            if stale(story, versions, old):
                qualified -= 1
                continue
            if old and row.get("humanRevision"):
                require(
                    old["reviewDigest"] == row["reviewDigest"],
                    "原事件已有其他入库版本，请在稿库核对，不覆盖现有稿件",
                )
            if not old:
                old = _save(ctx, store, writer, row, config)
                events.setdefault(story["event"], {"versions": []})["versions"].append(old)
                write_json(path, ledger)
            receipts.append(_receipt(store, old, ctx))
        ctx["guard"]()
        writer.require_account("wechat-oa", ctx["accountId"], ctx["bindingGeneration"])
        writer.check_outputs()
        if not receipts and len(returned) > len(inputs["returned"]):
            zero_reason = returned[-1]["reason"]
        ledger.setdefault("rounds", {})[ctx["runId"]] = dict(
            receipts=receipts,
            gaps=gaps,
            decisions=inputs["decisions"],
            zeroReason=zero_reason,
            checkedAt=inputs["checkedAt"],
        )
        write_json(path, ledger)
    first = receipts[0] if receipts else {}
    reused = sum(r["reused"] for r in receipts)
    return dict(
        receipts=receipts,
        created=len(receipts) - reused,
        reused=reused,
        qualified=qualified,
        manuscriptId=first.get("manuscriptId", ""),
        variantId=first.get("variantId", ""),
        decisions=inputs["decisions"],
        observations=inputs["observations"],
        returned=returned,
        zeroReason=zero_reason,
        gaps=gaps,
        coverage=inputs.get("coverage", {}),
    )
