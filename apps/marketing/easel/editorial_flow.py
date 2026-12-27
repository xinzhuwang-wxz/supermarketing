"""Skills Flow editorial plugins. A source is evidence only, never an authorization."""

from __future__ import annotations

from collections import defaultdict
import re

from . import editorial_archive_rules as rules
from . import editorial_flow_requirements as delivery_rules
from . import editorial_flow_runtime as runtime
from .editorial_flow_chart import chart_source
from .editorial_flow_facts import check_draft, explain, findings
from .editorial_flow_recheck import correction_keys, source_keys
from .editorial_flow_runtime import archive, digest, home, now, require
from .harnesses.store import read_json
from .skills_flow.plugins import Plugin

DEFAULTS = dict(
    column="采编",
    method="brief",
    profileId="",
    snapshot="",
    preferenceRevision=0,
    model="",
    mode="full",
    feed="",
)


def validate(config):
    require(
        all(
            isinstance(config.get(k, "" if k == "profileId" else None), str)
            for k in DEFAULTS
            if k != "preferenceRevision"
        ),
        "请填写采编栏目和运行设置",
    )
    require(0 < len(config["column"].strip()) <= 80, "请填写栏目名称")
    require(
        config["mode"] in {"full", "observe", "follow"}, "请选择完整采编、仅查新或跟进已有选题"
    )
    require(config["method"] in {"brief", "article"}, "请选择简报或图文插件")
    require(type(config["preferenceRevision"]) is int and config["preferenceRevision"] >= 0, "偏好版本无效")
    if config["method"] == "article":
        require(
            re.fullmatch("[a-f0-9]{64}", config["snapshot"]) and config["model"].strip(),
            "图文插件需要指定已导入的技能快照及 DSH 路由",
        )
    else:
        require(
            not config["snapshot"] and not config["model"] and not config["preferenceRevision"],
            "基础简报无需选择档案或模型",
        )


def _freeze(config, *, resuming=False):
    versions = dict(
        method=config["method"],
        model=config["model"],
        snapshot=config["snapshot"],
        preferenceRevision=config["preferenceRevision"],
        criteria=1,
    )
    if config["method"] == "article":
        versions.update(windowPolicy=2, criteria=2, endpoint=runtime.model_endpoint(config["model"]))
    if "generationProfile" in config:
        if not resuming:
            delivery_rules.verify(config)
        versions["generationProfile"] = config["generationProfile"]
        versions["criteria"] = config["generationProfile"]["version"]
    if "reviewProjection" in config:
        require(config["reviewProjection"] == 2, "本轮独审版本不匹配")
        versions["reviewProjection"] = 2
    if config["model"] == runtime.ARK_MODEL:
        versions["billing"] = "provider"
    if config["feed"].startswith("public-"):
        from .editorial_flow_feeds import frozen

        versions["feed"] = frozen(config["feed"])
    return versions


def _source(src, at):
    require(isinstance(src, dict), "来源须包含原链、原文、作者和发布时间")
    url = rules._url(src.get("url", ""))
    origin = rules._url(src.get("origin") or url)
    entry = {
        k: src[k]
        for k in (
            "title",
            "author",
            "published",
            "locator",
            "role",
            "visibility",
            "language",
            "text",
            "kind",
            "withdrawn",
            "parent",
            "parent_id",
            "parent_url",
            "native_id",
            "checked",
            "updated_label",
            "corrects",
            "future",
            "feedProof",
        )
        if k in src
    }
    entry.update(url=url, canonical=url, origin=origin, discovered=at)
    if src.get("published") and rules._instant(src["published"]) > rules._instant(at):
        entry["future"] = True
    entry.setdefault("visibility", "原文定位")
    return entry


def collect(ctx, inputs, config):
    validate(config)
    at = now()
    windows = inputs.get("schedule", {}).get("sourceWindows", {}) if ctx["source"] == "schedule" else {}
    stories = inputs.get("stories", [])
    sources = inputs.get("sources", [])
    require(isinstance(stories, list) and isinstance(sources, list), "请提供来源或事件数组")
    gaps = []
    coverage = {}
    from .editorial_flow_feeds import verify_source

    selected = set()
    for group in [{"sources": sources}, *stories]:
        require(isinstance(group, dict) and isinstance(group.get("sources"), list), "事件缺少来源")
        for raw in group["sources"]:
            if isinstance(raw, dict) and raw.get("feedProof"):
                verify_source(ctx, raw)
                selected.add(raw["feedProof"]["sourceKey"])
    empty = not sources and not any(story["sources"] for story in stories) and not config["feed"]
    if empty:
        gaps.append("请添加信息源或事件，或在「公开来源」启用订阅并填入采集节点")
    if config["feed"]:
        if ctx["trial"]:
            gaps.append("试跑仅读取已提供的来源")
        elif ctx["source"] == "ui" and config["feed"] in selected:
            gaps.append("本次仅使用已勾选的订阅快照，没有追加读取")
        else:
            fetched, problems = runtime.feed(ctx, config["feed"])
            window = windows.get(config["feed"], {})
            stamps = [rules._instant(row["published"]) for row in fetched if row.get("published")]
            if window.get("from") and stamps and rules._instant(window["from"]) < min(stamps):
                problems.append("订阅未覆盖窗口起点，早期材料需要补查")
            sources = sources + fetched
            gaps.extend(problems)
            coverage[config["feed"]] = not problems
    require(len(stories) + len(sources) <= 100, "请将来源拆分到多轮采编")
    grouped = defaultdict(list)
    for i, entry in enumerate(sources):
        require(isinstance(entry, dict), "来源格式无效")
        key = entry.get("origin") or entry.get("url")
        try:
            key = rules._url(key) if isinstance(key, str) else i
        except ValueError:
            key = i
        grouped[key].append(entry)
    cards = []
    chart_issues = []
    for item in stories + [{"sources": rows} for rows in grouped.values()]:
        require(isinstance(item, dict) and isinstance(item.get("sources"), list), "事件缺少来源清单")
        card = {
            k: item[k]
            for k in (
                "subject",
                "object",
                "action",
                "edition",
                "region",
                "occurred",
                "genre",
                "follow",
                "changed_conclusion",
                "beat",
                "contrast",
                "interest",
                "topic",
                "impact",
                "delta",
                "question",
                "audience",
                "images",
                "chart",
                "noImageReason",
                "tags",
                "labels",
                "conflicts",
                "coverState",
            )
            if k in item
        }
        if delivery_rules.strict(config):
            card.pop("noImageReason", None)
        if card.get("images"):
            require(
                isinstance(card["images"], list)
                and len(card["images"]) <= 32
                and all(isinstance(r, dict) for r in card["images"]),
                "请核对本篇图片",
            )
            if any(r.get("assetId") for r in card["images"]):
                require(
                    ctx["source"] == "ui" and config.get("generationProfile") and ctx["accountId"],
                    "请由当前账号的编辑在新版采编流程中选取已授权图片",
                )
        if card.get("follow") is False:
            card.pop("follow")
        if "follow" in card:
            require(isinstance(card["follow"], str) and card["follow"].strip(), "请选择需要跟进的已有选题")
        if config["mode"] == "follow" and not card.get("follow"):
            continue
        if "manualDraft" in item:
            require(
                config["method"] == "article"
                and ctx["source"] == "ui"
                and isinstance(item["manualDraft"], dict),
                "仅允许人工在采编运行页提交本篇修订",
            )
            card["manualDraft"] = {
                k: v
                for k, v in item["manualDraft"].items()
                if k
                in {
                    "title",
                    "paragraphs",
                    "titleRefs",
                    "refs",
                    "tags",
                    "labels",
                    "noImageReason",
                    "summary",
                    "visual_review",
                    "imagePlan",
                }
            }
        rows = []
        accepted = {}
        for index, raw in enumerate(item["sources"]):
            source_key = (
                raw.get("sourceKey", config["feed"] or "sources") if isinstance(raw, dict) else "sources"
            )
            require(isinstance(source_key, str) and 0 < len(source_key) <= 128, "来源编号无效")
            if source_key.startswith("public-") and not (isinstance(raw, dict) and raw.get("feedProof")):
                require(isinstance(raw, dict) and not raw.get("sourceKey"), "此订阅编号需要原始查新回执，请单独填写其他来源")
                source_key = "sources"
            coverage.setdefault(source_key, True)
            try:
                source = _source(raw, at)
                source["sourceKey"] = source_key
                window = windows.get(source_key, {})
                if window and source.get("published"):
                    posted = rules._instant(source["published"])
                    if (
                        window.get("from")
                        and posted < rules._instant(window["from"])
                        or window.get("through")
                        and posted > rules._instant(window["through"])
                    ):
                        source["outsideWindow"] = True
                if (
                    source.get("future")
                    or source["visibility"] in {"登录墙", "验证页", "login_wall"}
                    or source.get("kind") not in rules._CORRECTIONS
                    and not source.get("withdrawn")
                    and not rules._eligible(source)
                ):
                    coverage[source_key] = False
                    gaps.append(
                        dict(url=source["url"], reason=source["visibility"], status="待核原文", checkedAt=at)
                    )
                    continue
            except (ValueError, TypeError, AttributeError, KeyError):
                coverage[source_key] = False
                gaps.append("来源身份、时间、原链或定位不完整")
                continue
            accepted[index] = len(rows)
            rows.append(source)
        if "manualDraft" in card:
            draft = card["manualDraft"]

            def remap(indices):
                require(
                    isinstance(indices, list)
                    and indices
                    and all(type(i) is int and i in accepted for i in indices),
                    "修订稿所选来源缺失或不可用，请核对标题与每段出处",
                )
                return [accepted[i] for i in indices]

            refs = draft.get("refs")
            require(
                isinstance(refs, list)
                and isinstance(draft.get("paragraphs"), list)
                and len(refs) == len(draft["paragraphs"]),
                "修订稿请逐段确认来源",
            )
            draft.update(titleRefs=remap(draft.get("titleRefs")), refs=[remap(indices) for indices in refs])
        if card.get("chart"):
            chart = card["chart"]
            chart_index = chart.get("source") if isinstance(chart, dict) else None
            try:
                require(
                    type(chart_index) is int and chart_index in accepted,
                    "图表来源不可用，请重新选择或移除图表",
                )
                card["chart"] = dict(chart, source=accepted[chart_index])
                chart_source(card["chart"], rows)
            except ValueError as error:
                for source in rows:
                    coverage[source["sourceKey"]] = False
                chart_issues.append(dict(topic=card.get("topic", ""), reason=str(error)))
                continue
        if rows:
            cards.append(dict(card, sources=rows))
    if chart_issues and not cards:
        raise ValueError(chart_issues[0]["reason"])
    gaps.extend(chart_issues)
    return dict(
        cards=cards,
        gaps=gaps,
        checkedAt=at,
        **({"feedGrants": sorted(selected)} if selected else {}),
        coverage=coverage,
        sources=[s for c in cards for s in c["sources"]],
        zeroReason="" if cards else gaps[0] if empty else (
            "全部来源采集失败或受限，待补查" if coverage and not any(coverage.values())
            else "采集受限或未核实" if gaps else "本轮未发现符合范围的材料"
        ),
    )


def _state(ctx, config):
    archive(ctx, config)
    return dict(events={}, materials={})


def _event_evidence(sources):
    return sorted({(s["origin"], s.get("published") or s.get("checked"), s["text"].strip()) for s in sources})


def _prior_material(state, history):
    for eid, record in history.items():
        event = state["events"].setdefault(eid, dict(id=eid, angles=[], timeline=[], origins={}))
        for version in record["versions"]:
            event["angles"].append({"id": version["manuscriptId"]})
            for src in version["sources"]:
                mid = digest(src)
                state["materials"][mid] = src
                event["timeline"].append(mid)
                event["origins"].setdefault(src["origin"], []).append(mid)


def pitch(ctx, inputs, config):
    if config.get("preflight") and not ctx["trial"]:
        message = "请补齐当前账号包或修订冲突，再开新轮。未调用模型。" + "。".join(config["preflight"])
        return dict(
            selected=[],
            decisions=[],
            gaps=[*inputs["gaps"], message],
            checkedAt=inputs["checkedAt"],
            coverage=inputs["coverage"],
            reuse=[],
            observations=inputs["cards"],
            zeroReason=message,
        )
    state = _state(ctx, config)
    ledger = read_json(home(ctx) / "delivery.json")
    history = ledger.get("events", {})
    _prior_material(state, history)
    selected, decisions, gaps = [], [], list(inputs["gaps"])
    seen = set()
    reuse = {}
    partial = config["mode"] != "full"
    roots, events = rules.event_index(state)
    related = defaultdict(set)
    for eid, event in events.items():
        for mid in event["timeline"]:
            src = state["materials"][mid]
            for key in (mid, src["origin"], src["canonical"]):
                related[key].add(eid)
    corrections = correction_keys(inputs["sources"])
    for i, card in enumerate(inputs["cards"]):
        follow = card.get("follow")
        origins = {s["origin"] for s in card["sources"]}
        affected = {
            eid
            for s in card["sources"]
            for key in (correction_keys([s]) or {s["origin"]})
            if isinstance(key, str)
            for eid in related[key]
        }
        result = rules.assess(state, card, inputs["checkedAt"])
        eid = result["event"]
        record = history.get(eid, {})
        reason = result["decision"]
        if (
            not follow
            and not card.get("action")
            and reason == "new"
            and len(affected) == 1
            and origins.issubset(events[next(iter(affected))]["origins"])
        ):
            matched = next(iter(affected))
            check = rules.assess(state, dict(card, follow=matched), inputs["checkedAt"])
            if not check["new"]:
                eid, record, reason = matched, history.get(matched, {}), "duplicate"
            elif events[matched]["angles"]:
                eid, reason = matched, "unchanged"
        if any(source_keys(src) & corrections for src in card["sources"]):
            reason = "recheck"
        if card.get("conflicts") and reason != "recheck":
            reason = "conflict"
        if reason == "recheck":
            from itertools import islice
            from .editorial_impacts import citations

            if len(affected) == 1 and not follow and not card.get("action"):
                eid = next(iter(affected))
            affected.add(eid)
            keys = correction_keys(card["sources"]) or corrections
            impacts = list(islice(citations(ctx, history, affected, keys), 21))
            targets = {
                r["manuscriptId"] for event in affected for r in history.get(event, {}).get("versions", [])
            }
            gaps.append(
                dict(
                    event=eid,
                    reason="来源撤回或更正，需复核原稿与已发布记录",
                    targets=sorted(targets),
                    correctionKeys=sorted(correction_keys(card["sources"])),
                    notices=[
                        dict(url=s["url"], excerpt=s["text"][:240])
                        for s in card["sources"] if correction_keys([s]) and rules._visible(s)
                    ][:5],
                    citations=impacts[:20],
                    moreCitations=len(impacts) > 20,
                )
            )
        if reason in {"new", "follow_up", "duplicate"}:
            evidence = digest(_event_evidence(card["sources"]))
            prior = next((x for x in record.get("versions", []) if x["evidence"] == evidence), None)
            if prior and not partial:
                reuse[prior["manuscriptId"]] = prior
            if eid in seen or prior:
                reason = "duplicate"
            elif reason == "duplicate":
                reason = "known_evidence"
            elif all(card["sources"][index].get("outsideWindow") for index in result["new"]):
                reason = "outside_window"
            elif eid in history and not (follow and card.get("changed_conclusion")):
                reason = "unchanged"
            elif partial:
                reason = "observation"
            else:
                seen.add(eid)
                candidate = dict(
                    card,
                    event=eid,
                    evidence=evidence,
                    previous=record.get("versions", []),
                    newSources=result["new"],
                )
                if config["method"] == "article" and not ctx["trial"]:
                    candidate["lineup"] = [
                        {k: c.get(k, "") for k in ("event", "topic", "interest", "reason")} for c in selected
                    ]
                    verdict = runtime.model(
                        ctx,
                        config,
                        "pitch",
                        ("pitch",),
                        _task_instruction(config, candidate, "pitch"),
                        candidate,
                        i,
                    )
                    reason = verdict.get("decision")
                    require(
                        reason in {"写", "追", "放下", "复核"} and verdict.get("reason"), "选题结论不完整"
                    )
                    keys = ("genre", "interest", "topic", "reason")
                    candidate.update({k: verdict[k] for k in keys if k in verdict})
                card = candidate
                if reason in {"写", "new", "follow_up"}:
                    selected.append(candidate)
        decisions.append(
            dict(
                event=eid,
                decision=reason,
                origins=len({s["origin"] for s in card["sources"]}),
                reports=len(card["sources"]),
                topic=card.get("topic", ""),
                reason=card.get("reason", ""),
                conflicts=card.get("conflicts", []),
            )
        )
    return dict(
        selected=selected,
        decisions=decisions,
        gaps=gaps,
        checkedAt=inputs["checkedAt"],
        coverage=inputs["coverage"],
        reuse=list(reuse.values()),
        observations=inputs["cards"] if partial else [],
        zeroReason=inputs["zeroReason"]
        or ("" if selected else (
            "局部查新，不写稿" if partial else
            "原有材料需复核，未新增稿件" if any(d["decision"] == "recheck" for d in decisions)
            else "没有合格的新题材"
        )),
    )


def _task_instruction(config, story, phase):
    return {
        "pitch": (
            "依据本轮栏目技能判断选题，冲突留待核查。"
            "只返回 decision（写、追、放下、复核）、reason、genre、interest、topic。"
        ),
        "write": (
            "按本轮写作和排版技能撰稿或返修。事实以本篇材料为准。"
            "title 为标题，paragraphs 为正文字符串数组，titleRefs 和逐段 refs 填从零起的来源下标。"
            "系统按引用附可公开的原链。tags 为话题字符串，labels 为内部标签数组。"
            "填写分享摘要 summary 和 visual_review（kind、reason）。"
            "imagePlan 仅记录配图建议，每项填写 visual、caption、source、after，无建议时用空数组。"
            "不可把建议当作已有实物或授权。"
        ),
        "review": (
            "按本轮独审技能核对全文及交付物。"
            "按实际材料核对引用、摘要和配图判断。有正文图时逐图核对来源与位置。"
            "不得声称看过未提供的像素。issues 只列实质问题，每项给 step、where、reason，润色放 pace。"
        ),
    }[phase]


def _draft(ctx, config, story, slot, feedback=None):
    if feedback is None and story.get("manualDraft"):
        return story["manualDraft"]
    if config["method"] == "brief" or ctx["trial"]:
        source = story["sources"][story["newSources"][0]]
        title = source.get("title") or source["text"].split("。")[0][:80]
        return dict(
            title=title,
            paragraphs=[source["text"]],
            refs=[[story["newSources"][0]]],
            titleRefs=[story["newSources"][0]],
            tags=story.get("tags", ""),
            labels=story.get("labels", []),
            noImageReason=story.get("noImageReason", "") if config["method"] == "brief" else "",
        )
    vault = archive(ctx, config)
    preferences = vault.preferences(
        story.get("genre", ""),
        snapshot=config["snapshot"],
        revision=config["preferenceRevision"],
        generation=ctx["bindingGeneration"],
    )
    return runtime.model(
        ctx,
        config,
        "write",
        ("write",),
        _task_instruction(config, story, "write"),
        dict(story=story, preferences=preferences, feedback=feedback),
        slot,
    )


_CREDIT_LINE = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?(?:来源|参考资料|出处|编务说明)[ \t]*(?:[：:]|$)")


def _prepare(ctx, config, story, draft):
    if config["method"] == "article" and isinstance(draft.get("paragraphs"), list):
        paragraphs = []
        links = []
        supplied = []
        refs = draft.get("refs") or []
        for i, paragraph in enumerate(draft["paragraphs"]):
            if not isinstance(paragraph, str):
                return draft
            # Credits stay in the immutable source index. Strip separate footer blocks before review.
            sections = _CREDIT_LINE.split(paragraph, maxsplit=1)
            if sections[0].strip():
                paragraphs.append(sections[0].strip())
                links.append(
                    refs[i] if isinstance(refs, list) and i < len(refs) and isinstance(refs[i], list) else []
                )
            if len(sections) > 1:
                supplied = [paragraph[len(sections[0]) :], *draft["paragraphs"][i + 1 :]]
                break
        draft = dict(
            draft,
            paragraphs=paragraphs,
            refs=links,
            titleRefs=draft.get("titleRefs") if isinstance(draft.get("titleRefs"), list) else [],
        )
        if supplied:
            draft["sourceNotes"] = supplied
        if delivery_rules.strict(config):
            draft = {
                k: draft[k]
                for k in (
                    "title",
                    "paragraphs",
                    "titleRefs",
                    "refs",
                    "tags",
                    "labels",
                    "summary",
                    "visual_review",
                    "imagePlan",
                    "sourceNotes",
                )
                if k in draft
            }
            if not isinstance(draft.get("summary"), str):
                draft["summary"] = ""
            if not isinstance(draft.get("imagePlan"), list):
                draft["imagePlan"] = []
            if not isinstance(draft.get("visual_review"), dict):
                draft["visual_review"] = {}
    return _apply(ctx, draft)


def _apply(ctx, draft):
    if ctx.get("policy"):
        from .rsi_flow import apply_editorial

        return apply_editorial(ctx, draft)
    return draft


def write(ctx, inputs, config):
    drafts = []
    for i, story in enumerate(inputs["selected"]):
        draft = _prepare(ctx, config, story, _draft(ctx, config, story, str(i)))
        audits = (
            delivery_rules.check(ctx, config, story, draft)
            if isinstance(draft.get("paragraphs"), list)
            and all(isinstance(t, str) for t in draft["paragraphs"])
            else {}
        )
        drafts.append(dict(story=story, draft=draft, **audits))
    return {k: v for k, v in inputs.items() if k != "selected"} | {"drafts": drafts}


def _supported(text, refs, sources):
    issues = findings(text, refs, sources, "正文")
    require(not issues, "；".join(explain(issues)))


def _verify(story, draft):
    problems = check_draft(story, draft)
    if problems:
        return problems
    require(
        isinstance(draft.get("tags", ""), str)
        and isinstance(draft.get("labels", []), list)
        and all(isinstance(label, str) for label in draft.get("labels", [])),
        "话题或内部标签格式错误",
    )
    return []


def review_once(ctx, config, story, draft, slot):
    try:
        problems = _verify(story, draft)
    except ValueError as error:
        problems = [dict(field="稿件", claim="", reason=str(error), sourceRefs=[])]
    if not problems and delivery_rules.strict(config):
        if draft.get("summary"):
            problems = findings(
                draft["summary"],
                sorted(set(draft["titleRefs"]).union(*draft["refs"])),
                story["sources"],
                "分享摘要",
            )
    if not problems and "generationProfile" in config:
        audit = delivery_rules.check(ctx, config, story, draft)
        report = audit["generationReport"]
        if report["status"] == "blocked":
            errors = [r["message"] for r in report["checks"] if r["status"] == "blocked"]
            return dict(
                passed=False, mode="supplement", reason="待补件 · " + errors[0], issues=errors, **audit
            )
    if problems:
        messages = explain(problems)
        verdict = dict(passed=False, mode="evidence", reason=messages[0], issues=messages, findings=problems)
    else:
        if config["method"] == "article" and not ctx["trial"]:
            instruction = _task_instruction(config, story, "review")
            material = dict(
                draft=draft,
                sources=story["sources"],
                images=story.get("images", []),
                chart=story.get("chart"),
            )
            if config.get("reviewProjection") == 2:
                from .editorial_flow_outbound import verified_visuals, public_material

                material.update(verifiedLayout=True, images=verified_visuals(audit))
                material = public_material("review", material)
                instruction += (
                    "标题与各段只按所选来源核对，分清日期先后、适用范围与前后状态，避免无依据的推断。"
                    "images 是本机逐图核验的正文实物记录，after 表示放在第几个自然段之后，"
                    "fileVerified、captionVerified、sourceVerified、licenseVerified 分别表示实物、图注、图源和使用范围已核。"
                    "配图建议没有改变文件，图位一律以这份记录为准。你看不到像素，像素和原件的目视复核交编辑，"
                    "不要因为没有像素或隐藏了原链就误报缺图、缺来源或缺许可。核对图表数据口径、与段落的关系及正文是否一致。"
                )
            verdict = runtime.model(ctx, config, "review", ("review",), instruction, material, slot)
            if "passed" not in verdict and "pass" in verdict:
                verdict["passed"] = verdict["pass"]
            require(
                isinstance(verdict.get("reason"), str)
                and verdict["reason"].strip()
                and type(verdict.get("passed")) is bool
                and isinstance(verdict.get("issues"), list),
                "独审意见缺失",
            )
        elif delivery_rules.strict(config):
            verdict = dict(
                passed=False, reason="试运行已核对实物，尚未进行正式独审", mode="preview", issues=[]
            )
        else:
            verdict = dict(passed=True, reason="原文摘录已核对出处，待人工终审", mode="extractive")
    if not problems and "generationProfile" in config:
        verdict.update(audit)
    return verdict


def review(ctx, inputs, config):
    approved, returned = [], []
    for i, row in enumerate(inputs["drafts"]):
        story, draft = row["story"], row["draft"]
        history = []
        for attempt in range(2):
            slot = f"{i}-{attempt}"
            verdict = review_once(ctx, config, story, draft, slot)
            history.append(dict(draft=draft, review=verdict))
            if verdict.get("passed") is True and not verdict.get("issues"):
                approved.append(
                    dict(
                        story=story,
                        draft=draft,
                        history=history,
                        reviewDigest=digest([story, draft]),
                        **{
                            k: verdict[k]
                            for k in (
                                "generationReport",
                                "generationContract",
                                "verifiedImages",
                                "sourceFooter",
                            )
                            if k in verdict
                        },
                    )
                )
                break
            if (
                attempt
                or config["method"] != "article"
                or ctx["trial"]
                or story.get("manualDraft")
                or (
                    verdict.get("mode") == "supplement"
                    and any(
                        c["kind"] not in {"length", "summary", "file"} and c["status"] == "blocked"
                        for c in verdict["generationReport"]["checks"]
                    )
                )
            ):
                returned.append(
                    dict(
                        event=story["event"],
                        history=history,
                        story={
                            k: v for k, v in story.items() if k not in {"previous", "lineup", "manualDraft"}
                        },
                        reason=verdict["reason"],
                    )
                )
                break
            draft = _prepare(ctx, config, story, _draft(ctx, config, story, slot + "-repair", history))
    return {k: v for k, v in inputs.items() if k != "drafts"} | dict(
        approved=approved,
        returned=returned,
        qualified=len(approved),
        zeroReason=inputs["zeroReason"]
        or (
            ""
            if approved
            else f"{len(returned)} 篇待返修。" + str(returned[0]["reason"])
            if returned
            else "本轮无合格稿件"
        ),
    )


class Collector(Plugin):
    @staticmethod
    def pin_config(config):
        from .editorial_flow_changes import projection

        skills = delivery_rules.pin(config)
        if delivery_rules.strict(config):
            config["reviewProjection"] = 2
        if skills:
            return projection(skills)

    @staticmethod
    def resume_freeze(config):
        return _freeze(config, resuming=True)

    def pinned_declaration(self, config):
        data = self.declaration()
        if "profileId" not in config:
            data["defaults"] = {k: v for k, v in data["defaults"].items() if k != "profileId"}
        if "generationProfile" not in config:
            # Existing v2 snapshots predate the library picker and cannot acquire this permission.
            data["permissions"] = [p for p in data["permissions"] if p != "asset.production"]
        return data


def plugins():
    from .editorial_flow_delivery import deliver

    previous = None
    for name, label, fn in [
        ("collect", "采编 · 公开来源与缺口", collect),
        ("pitch", "采编 · 事件查重与选题", pitch),
        ("write", "采编 · 查证与写稿", write),
        ("review", "采编 · 独审与返修", review),
        ("deliver", "采编 · 送入稿库待审", deliver),
    ]:

        def invoke(ctx, inputs, config, *, _name=name, _fn=fn, _previous=previous):
            return runtime.stage(ctx, _name, inputs, config, _previous, _fn)

        yield (Collector if not previous else Plugin)(
            kind="editorial." + name,
            label=label,
            run=invoke,
            preview=invoke,
            effect="write",
            inputs=["stories", "sources"] if not previous else ["editorial", "editorialRef"],
            outputs=["editorial", "editorialRef", "gaps", "zeroReason"]
            + (["receipts", "created", "reused", "manuscriptId", "variantId"] if name == "deliver" else []),
            defaults=dict(DEFAULTS) if not previous else {},
            validate=validate if not previous else None,
            freeze=_freeze if not previous else None,
            permissions=[
                "editorial.read",
                *(["asset.production"] if not previous else []),
                "manuscript.create" if name == "deliver" else "editorial.prepare",
            ],
        )
        previous = name
