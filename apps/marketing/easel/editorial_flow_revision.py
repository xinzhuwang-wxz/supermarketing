"""Editor actions at the final human checkpoint of an existing editorial run."""

from __future__ import annotations

from copy import deepcopy
import re
import time

from . import editorial_flow_runtime as runtime
from . import editorial_flow_requirements as delivery_rules
from .article_copy import article_text
from .editorial_flow import review_once
from .editorial_flow_facts import check_draft, explain
from .harnesses.store import read_json
from .skills_flow.graph import bounded, digest, require


def _find(packet, base):
    rows = [r for r in packet["approved"] + packet.get("needsRevision", []) if r["reviewDigest"] == base]
    require(
        len(rows) == 1 and base == runtime.digest([rows[0]["story"], rows[0]["draft"]]),
        "这篇稿件已改变，请刷新后核对最新版本",
        409,
    )
    return rows[0]


def _owned(ctx, inputs, *, returned_preview=False):
    packet = inputs.get("editorial", {})
    ref = inputs.get("editorialRef")
    require(
        isinstance(ref, str)
        and re.fullmatch("[0-9a-f]{64}", ref)
        and isinstance(packet, dict)
        and packet.get("stage") == "review",
        "待审材料缺少原始审校记录",
        409,
    )
    record = read_json(runtime._run_home(ctx) / (ref + ".json"))
    require(packet == record.get("result", {}).get("editorial"), "审校记录与原回执不一致", 409)
    config = packet["config"]
    require(
        config.get("method") == "article" and config.get("windowPolicy") == 2 and "grantRevision" in config,
        "当前稿件缺少可恢复的审校配置",
        409,
    )
    from .editorial_flow_feeds import _active

    try:
        for key in packet.get("feedGrants", []):
            _active(ctx, key)
        if config.get("feed"):
            _active(ctx, config["feed"])
        if returned_preview:
            runtime.verify_returned_archive(ctx, config)
        else:
            runtime.archive(ctx, config)
        require(config["model"] in runtime.policy(ctx).get("models", []), "采编模型授权已失效", 403)
    except ValueError as error:
        require(False, str(error), 403)
    return packet


def _changed(row, body):
    title, paragraphs = body.get("title"), body.get("paragraphs")
    require(
        isinstance(title, str)
        and title.strip()
        and len(title) <= 1000
        and isinstance(paragraphs, list)
        and paragraphs
        and all(isinstance(p, str) and p.strip() for p in paragraphs)
        and len("\n\n".join(paragraphs)) <= 100000,
        "请填写完整标题和非空正文段落",
    )
    text = "\n\n".join(paragraphs)
    require(
        article_text(title) == title and article_text(text) == text, "稿库会改变这段文字，请先核对后再送审"
    )
    previous = row["draft"]

    def selected(indices, label):
        require(
            isinstance(indices, list)
            and indices
            and all(type(i) is int and 0 <= i < len(row["story"]["sources"]) for i in indices)
            and len(indices) == len(set(indices)),
            f"请为{label}确认实际采用的来源",
        )
        return sorted(indices)

    title_refs = body.get("titleRefs", previous["titleRefs"] if title == previous["title"] else [])
    if "refs" in body:
        supplied = body["refs"]
        require(isinstance(supplied, list) and len(supplied) == len(paragraphs), "请逐段确认实际采用的来源")
    else:
        supplied = [
            previous["refs"][i] if i < len(previous["paragraphs"]) and p == previous["paragraphs"][i] else []
            for i, p in enumerate(paragraphs)
        ]
    draft = dict(
        previous,
        title=title,
        paragraphs=paragraphs,
        refs=[selected(indices, f"第 {i} 段") for i, indices in enumerate(supplied, 1)],
        titleRefs=selected(title_refs, "标题"),
    )
    if "summary" in body:
        require(isinstance(body["summary"], str) and len(body["summary"]) <= 1000, "请填写分享摘要")
        draft["summary"] = body["summary"].strip()
    if "visualReview" in body:
        visual = body["visualReview"]
        require(
            isinstance(visual, dict)
            and visual.get("kind") in ("chart", "source", "illustration")
            and isinstance(visual.get("reason"), str)
            and 0 < len(visual["reason"].strip()) <= 1000,
            "请说明配图类型和具体阅读价值",
        )
        draft["visual_review"] = dict(kind=visual["kind"], reason=visual["reason"].strip())
    issues = check_draft(row["story"], draft)
    require(not issues, "。".join(explain(issues))[:400])
    return draft


def validate_confirmation(service, run, step, reviews=None, approved_only=None):
    packet = step["inputs"].get("editorial")
    if not isinstance(packet, dict) or packet.get("stage") != "review":
        return
    if packet.get("needsRevision"):
        require(
            approved_only is True and packet.get("approved") and run["source"] == "ui" and not run["trial"],
            "还有退修稿，请选择仅交合格稿或先完成复审",
            409,
        )
    if (
        run["trial"]
        or run["source"] not in ("ui", "schedule")
        or packet.get("config", {}).get("method") != "article"
    ):
        return
    ctx = dict(
        app=service.app,
        accountId=run["accountId"],
        bindingGeneration=run["bindingGeneration"],
        flowId=step["flowId"],
        runId=run["id"],
        version=step["version"],
        source=run["source"],
        trial=False,
    )
    _owned(ctx, step["inputs"])
    if delivery_rules.strict(packet["config"]):
        require(isinstance(reviews or {}, dict), "请核对本版审校记录")
        for row in packet["approved"]:
            delivery_rules.certify(ctx, row, packet["config"], (reviews or {}).get(row["reviewDigest"]))


def prepare(service, run, wait, body):
    """Called under the engine's write transaction and run lock, before the old wait is consumed."""
    require(
        run["accountId"] and not run["trial"] and run["source"] == "ui",
        "请在所属账号的人工正式运行中修订",
        403,
    )
    require(
        wait["flowId"] == run["flowId"]
        and wait["version"] == run["version"]
        and run["snapshot"]["nodes"][wait["nodeId"]]["kind"] == "human"
        and wait["status"] == "waiting",
        "原审校等待已失效",
        409,
    )
    ctx = dict(
        app=service.app,
        accountId=run["accountId"],
        bindingGeneration=run["bindingGeneration"],
        flowId=run["flowId"],
        runId=run["id"],
        version=run["version"],
        source=run["source"],
        trial=False,
    )
    nodes = run["snapshot"]["nodes"]
    require(
        any(
            e["source"] == wait["nodeId"] and nodes[e["target"]]["kind"] == "editorial.deliver"
            for e in run["snapshot"]["graph"]["edges"]
        ),
        "只可修改稿库交接前的审校稿",
        409,
    )
    inputs = wait["inputs"]
    packet = _owned(ctx, inputs)
    config = packet["config"]
    row = _find(packet, body.get("baseDigest"))
    versions = (
        read_json(runtime.home(ctx) / "delivery.json")
        .get("events", {})
        .get(row["story"]["event"], {})
        .get("versions", [])
    )
    require(
        not any(x["evidence"] == row["story"]["evidence"] for x in versions),
        "这篇稿件已入库，请从稿件工作室核对已存版本",
        409,
    )
    require(
        len(run["steps"]) + 2 <= run["snapshot"]["graph"].get("maxSteps", 256),
        "剩余流程步数不足，请核对原任务",
        409,
    )
    action_id = digest([run["id"], wait["waitId"], body["requestId"], body["baseDigest"], body["action"]])
    edit = dict(
        action=body["action"],
        baseDigest=body["baseDigest"],
        requestId=body["requestId"],
        waitId=wait["waitId"],
        actor="editor",
        at=runtime.now(),
    )
    if body["action"] == "reviseEditorial":
        require(body.get("confirmed") is True, "请确认将修订稿交给原模型独审")
        story = dict(row["story"])
        require(
            delivery_rules.strict(config)
            or not any(k in body for k in ("summary", "visualReview", "images", "chart")),
            "旧版稿件保留原交付字段，请重新启用流程后补图",
            409,
        )
        if delivery_rules.strict(config):
            from .editorial_flow_chart import chart_source

            if "chart" in body:
                if body["chart"] is None:
                    story.pop("chart", None)
                else:
                    require(isinstance(body["chart"], dict), "请核对图表")
                    chart_source(body["chart"], story["sources"])
                    story["chart"] = body["chart"]
            if "images" in body:
                require(
                    isinstance(body["images"], list) and all(isinstance(r, dict) for r in body["images"]),
                    "请核对图片",
                )
                story["images"] = body["images"]
        edit["draft"] = _changed(dict(row, story=story), body)
        require(edit["draft"] != row["draft"] or story != row["story"], "稿件没有变化，无需重复独审")
        if delivery_rules.strict(config):
            report = delivery_rules.check(ctx, config, story, edit["draft"])["generationReport"]
            errors = [r["message"] for r in report["checks"] if r["status"] == "blocked"]
            require(not errors, "本次未调用模型。" + "；".join(errors)[:580], 409)
            edit["story"] = story
        if config["model"] == runtime.ARK_MODEL:
            count = len(list((runtime._run_home(ctx) / "model").glob("*.pending")))
            used = max(packet["providerBilling"]["admitted"], count)
            limit = min(config["maxModelCalls"], runtime.ark_limit())
            require(
                used + 1 <= limit,
                f"本轮已用 {used} 次，上限 {limit} 次。复审需要一次请求，未发起调用。",
                409,
            )
    else:
        require(row in packet["approved"], "这篇稿件已经退修", 409)
        reason = body.get("reason", "")
        require(isinstance(reason, str) and len(reason) <= 1000, "退修意见最多 1000 字")
        edit["reason"] = reason.strip() or "编辑退修，等待修改"
    bounded(edit)
    wait.update(status="superseded", supersededBy=action_id, endedAt=time.time())
    run["steps"].append(
        dict(
            nodeId=wait["nodeId"],
            path=wait["path"],
            attempt=wait["attempt"] + 1,
            actionId=action_id,
            status="running",
            inputs=inputs,
            output={},
            error="",
            startedAt=time.time(),
            flowId=run["flowId"],
            version=run["version"],
            effect="write",
            port="",
            message=wait["message"],
            cost=None if config["model"] == runtime.ARK_MODEL and "draft" in edit else 0,
            editorialEdit=edit,
        )
    )
    run["reviewing"] = action_id


def resolve(ctx, step):
    """Run one independent review with the same request identity on restart."""
    edit = step["editorialEdit"]
    inputs = step["inputs"]
    _owned(ctx, inputs)

    def change(ctx, packet, config):
        packet = deepcopy(packet)
        row = _find(packet, edit["baseDigest"])
        if "draft" in edit:
            draft = edit["draft"]
            story = edit.get("story", row["story"])
            verdict = review_once(ctx, config, story, draft, "human")
            row = dict(
                row,
                story=story,
                **{
                    k: verdict[k]
                    for k in ("generationReport", "generationContract", "verifiedImages", "sourceFooter")
                    if k in verdict
                },
            )
        else:
            draft = row["draft"]
            verdict = dict(mode="editor", reason=edit["reason"], passed=False, issues=[])
        event = dict(
            draft=draft,
            review=verdict,
            editorialEdit={k: v for k, v in edit.items() if k not in ("draft", "story")},
        )
        updated = dict(
            row,
            draft=draft,
            reviewDigest=runtime.digest([row["story"], draft]),
            history=[*row["history"], event],
            humanRevision=ctx["actionId"],
        )
        for key in ("approved", "needsRevision"):
            packet[key] = [old for old in packet.get(key, []) if old["reviewDigest"] != edit["baseDigest"]]
        passed = verdict.get("passed") is True and not verdict.get("issues")
        packet["approved" if passed else "needsRevision"].append(updated)
        packet.update(
            qualified=len(packet["approved"]), zeroReason="" if packet["approved"] else verdict["reason"]
        )
        return packet

    result = runtime.stage(ctx, "review", inputs, {}, "review", change)
    result = {**inputs, **result}
    bounded(result)
    return result
