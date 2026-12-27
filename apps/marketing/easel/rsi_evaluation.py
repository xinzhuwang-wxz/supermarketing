"""Closed, local text edits and paired independent review. No tool or prompt execution."""

from datetime import datetime, timedelta, timezone
import re
import secrets
from statistics import mean
from uuid import uuid4

from fastapi import HTTPException

from .improvement_trials import compare
from .skills_flow.graph import bounded, digest, require

from .rsi_methods import LEVELS, OPTIONS, snapshot, transform

DEFAULTS = dict(allowed=[], auto=[], budgetFen=1000, trialDays=7, trialRuns=3, valueWeight=60)
DAYS = 30


def text(obj, field, limit=2000):
    value = obj.get(field)
    require(
        isinstance(value, str) and value.strip() and len(value) <= limit,
        f"请检查 {field} 文本（最多 {limit} 字）",
    )
    return value


def number(v, limit=10**10, *, integer=True):
    require((type(v) is int or not integer and type(v) is float) and 0 <= v <= limit, "数值缺失或超出范围")
    return v


def settings(obj):
    require(isinstance(obj, dict) and obj.keys() == DEFAULTS.keys(), "请完整设置范围、预算和试用窗口")
    for name in ("allowed", "auto"):
        values = obj[name]
        require(
            isinstance(values, list) and all(type(i) is int and i in range(1, 5) for i in values),
            "仅可授权 L1 到 L4 的本地改动",
        )
    require(set(obj["auto"]) <= set(obj["allowed"]), "自动试用超出可实验范围")
    number(obj["budgetFen"])
    number(obj["valueWeight"], 100)
    require(number(obj["trialDays"], 90) and number(obj["trialRuns"], 100), "请设置试用天数与轮数")
    return obj


def canonical(value):
    return digest(re.sub(r"\s+", "", value).casefold())


def prepare(samples, measured, lookup):
    require(isinstance(samples, list) and len(samples) <= 100, "请提交至多 100 件独立样本")
    units, seen = [], set()
    for raw in samples:
        require(
            isinstance(raw, dict) and raw.get("split") in ("calibration", "selection", "holdout"), "请区分校准、选择与留出样本"
        )
        fields = {"event", "material", "cohort", "split"} | ({"runId"} if measured else {"title", "body"})
        require(raw.keys() == fields, "实测使用本流程运行编号，合成使用标题与正文，禁止另传候选或规则")
        unit = dict(
            split=raw["split"],
            cohort=text(raw, "cohort", 80),
            event=text(raw, "event", 180),
            material=text(raw, "material", 50000),
        )
        if measured:
            unit.update(lookup(raw["runId"]))
        else:
            unit.update(title=text(raw, "title"), body=text(raw, "body", 50000))
        bounded(unit)
        require(
            not any(
                re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]{1,64}@[\w.-]{1,255}\.[A-Za-z]{2,}", unit[k])
                for k in ("title", "body", "material", "event")
            ),
            "请先去除联系电话和邮箱，再提交复核",
        )
        identity = {canonical(unit[k]) for k in ("event", "material", "body")}
        identity.update(unit.get("sourceHashes", []))
        require(not identity & seen, "事件、原始材料或正文重复，校准与留出须独立")
        seen.update(identity)
        unit.update(
            materialDigest=digest(unit["material"]), inputDigest=digest(unit), identity=sorted(identity)
        )
        units.append(unit)
    require(len({digest(u.get("condition")) for u in units}) <= 1, "样本节点、栏目、模型或偏好版本不一致")
    bounded(units, 1_048_576)
    return units


def recommend(allowed, units, feedback):
    # Selection only sees calibration drafts and verified edit types. Never use holdout scores.
    calibration = [u for u in units if u["split"] == "calibration"]
    selection = [u for u in units if u["split"] == "selection"]
    edits = [r for r in feedback if r["kind"] in ("edit", "reject") and not r["revoked"]]
    keys = [k for k, v in LEVELS.items() if v in allowed]
    require(keys, "请先授权至少一项可试验范围", 403)

    def coverage(key):
        return sum(transform(u, key) != {k: u[k] for k in ("title", "body")} for u in calibration)

    # Count repeated editorial reasons once per work. A note can only vote for a fixed local rule.
    cues = {
        "spacing": ("空白", "空格", "缩进"),
        "paragraph": ("分段", "太长", "长段"),
        "punctuation": ("标点", "逗号", "句号"),
        "direct": ("删开场", "删除开场", "寒暄", "删掉开场"),
        "lead": ("导读", "首段", "开头"),
        "tutorial": ("操作步骤", "动作排序", "教程顺序"),
        "abstract": ("摘要", "重点", "要点"),
    }

    def rank(key):
        votes = {r["runId"] for r in edits if any(cue in r["note"] for cue in cues.get(key, ()))}
        hits = coverage(key)
        selected = sum(transform(u, key) != {k: u[k] for k in ("title", "body")} for u in selection)
        return (bool(hits), len(votes), selected, hits)

    key = max(keys, key=rank)
    label = next(o["label"] for o in OPTIONS if o["key"] == key).split(" · ")[-1]
    _, votes, _, changed = rank(key)
    return (
        key,
        f"建议试试「{label}」。近 {DAYS} 天有 {len(edits)} 条改稿或退稿记录，其中 {votes} 次任务的意见与这项改动相关。"
        f"按此方法，{len(calibration)} 篇校准稿中有 {changed} 篇会改变。目标是在质量不降的前提下，每篇少返工至少 1 分钟。",
    )


def freeze(body, config, lookup, feedback):
    origin = body.get("classification")
    require(origin in ("synthetic", "measured"), "请标注合成或离线实测")
    units = prepare(body.get("samples"), origin == "measured", lookup)
    held_runs = {u["runId"] for u in units if u["split"] != "calibration" and "runId" in u}
    feedback = [r for r in feedback if r["runId"] not in held_runs]
    key = text(body, "key")
    if key == "auto":
        key, hypothesis = recommend(config["allowed"], units, feedback)
    else:
        hypothesis = text(body, "hypothesis")
    require(LEVELS.get(key) in config["allowed"], "该对象未授权，系统或评价改动请提交独立提案", 403)
    version = snapshot(key, body.get("steps"))
    limits = {}
    for metric, name in (("minutes_per_adopted", "baselineMinutes"), ("fen_per_adopted", "baselineFen")):
        base = number(body.get(name), integer=False)
        limits[metric] = dict(baseline_mean=base, upper_limit=base, minimum_improvement=1)
    held = [u for u in units if u["split"] == "holdout"]
    end = datetime.now(timezone.utc)
    standard = dict(
        version="paired-1",
        repeats=2,
        firstPassFloor=0.8,
        thresholds=limits,
        minimumIndependentUnits=max(2, len(held)),
        window=[(end - timedelta(days=DAYS)).isoformat(), end.isoformat()],
        stops=["fact", "rights", "privacy", "permission", "budget", "regression", "missing"],
        rollback="original",
        settings=config,
    )
    packets = []
    changed = 0
    for u in held:
        old = dict(title=u["title"], body=u["body"])
        new = transform(u, key, version)
        changed += old != new
        first = secrets.randbelow(2)
        for repeat in (1, 2):
            left = first == repeat - 1
            packets.append(
                dict(
                    id=uuid4().hex,
                    left=new if left else old,
                    right=old if left else new,
                    candidate="left" if left else "right",
                    repeat=repeat,
                    cohort=u["cohort"],
                    inputDigest=u["inputDigest"],
                    material=u["material"],
                )
            )
    secrets.SystemRandom().shuffle(packets)
    reason = ""
    if len(held) < 2 or not any(u["split"] == "calibration" for u in units):
        reason = "至少需要一件校准和两件独立留出作品"
    elif any(u["split"] == "selection" for u in units) and not any(
        transform(u, key, version) != dict(title=u["title"], body=u["body"])
        for u in units if u["split"] == "selection"
    ):
        reason = "候选未改变选择集中的任何作品，请核查方法适用范围"
    elif any(u.get("costPending") for u in units):
        reason = "原轮费用尚未核清，无法验证试验预算"
    elif not changed:
        reason = "候选没有改变任何留出作品"
    return dict(
        feedbackIds=[r["id"] for r in feedback if r["kind"] in ("edit", "reject")],
        objectVersion=version,
        author=text(body, "author", 120),
        key=key,
        level=LEVELS[key],
        hypothesis=hypothesis,
        classification=origin,
        units=units,
        packets=packets,
        standard=standard,
    ), reason


def observation(packet, side, grade, weight):
    scores = ("value", "diversity", "narrative", "audience")
    require(
        isinstance(grade, dict)
        and grade.keys() == set(scores) | {"firstPass", "adopted", "minutes", "costFen", "issues"},
        "请完整填写盲评各项",
    )
    for name in scores:
        number(grade[name], 100)
    issues = grade["issues"]
    require(
        isinstance(issues, list) and all(i in ("fact", "rights", "privacy", "permission") for i in issues),
        "请核对事实、权利、隐私与权限",
    )
    require(all(type(grade[k]) is bool for k in ("firstPass", "adopted")), "请确认一稿通过与采用情况")
    number(grade["minutes"], 100000, integer=False)
    if grade["costFen"] is not None:
        number(grade["costFen"])
    return dict(
        grade,
        arm="candidate" if side == packet["candidate"] else "baseline",
        cohort=packet["cohort"],
        repeat=packet["repeat"],
        unit=packet["inputDigest"],
        score=(weight * grade["value"] + (100 - weight) * grade["diversity"]) / 100,
        factErrors=int("fact" in issues),
        rightsErrors=int("rights" in issues),
    )


def replay(frozen):
    """Re-run the pinned local edit and check both blind packets, without invoking the workflow."""
    version = frozen["objectVersion"]
    if version.get("permissions") or version.get("costFen") != 0:
        return dict(ok=False, reason="本地重放要求零费用且不增加权限", records=[])
    records = []
    for unit in frozen["units"]:
        if unit["split"] != "holdout":
            continue
        baseline = dict(title=unit["title"], body=unit["body"])
        try:
            candidate = transform(unit, frozen["key"], version)
        except HTTPException:
            return dict(ok=False, reason="本机方法依赖已变化，请重新冻结", records=records)
        pairs = [p for p in frozen["packets"] if p["inputDigest"] == unit["inputDigest"]]
        ok = (
            len(pairs) == 2
            and {p["repeat"] for p in pairs} == {1, 2}
            and {p["candidate"] for p in pairs} == {"left", "right"}
            and all(
                p["material"] == unit["material"]
                and p["cohort"] == unit["cohort"]
                and p[p["candidate"]] == candidate
                and p["right" if p["candidate"] == "left" else "left"] == baseline
                for p in pairs
            )
        )
        records.append(dict(inputDigest=unit["inputDigest"], originalDigest=digest(baseline),
                            outputDigest=digest(candidate), ok=ok))
    valid = bool(records) and all(r["ok"] for r in records) and len(records) * 2 == len(frozen["packets"])
    return dict(ok=valid, reason="" if valid else "换序盲包与原稿或重放结果不一致", records=records)


def evaluate(frozen, grades):
    standard = frozen["standard"]
    config = standard["settings"]
    packets = {p["id"]: p for p in frozen["packets"]}
    require(isinstance(grades, list), "请提交成对评分")
    rows = []
    for g in grades:
        require(isinstance(g, dict) and g.keys() == {"id", "left", "right"}, "每组均需左右评分")
        p = packets.pop(text(g, "id"), None)
        require(p, "盲包编号重复或不属于本批", 409)
        for side in ("left", "right"):
            rows.append(observation(p, side, g[side], config["valueWeight"]))
    state, reason, metrics = compare(standard, rows, config["budgetFen"])
    metrics["disagreements"] = []
    metrics["units"] = len({r["unit"] for r in rows})
    metrics["spentFen"] = sum(r["costFen"] or 0 for r in rows)
    for arm in ("candidate", "baseline"):
        group = metrics[arm]
        observations = [r for r in rows if r["arm"] == arm]
        for unit in sorted({r["unit"] for r in observations}):
            records = [r for r in observations if r["unit"] == unit]
            if len({digest({k: v for k, v in r.items() if k != "repeat"}) for r in records}) > 1:
                metrics["disagreements"].append(dict(unit=unit, arm=arm, records=records))
        for name, subset in [(None, group["total"]), *group["byCohort"].items()]:
            batch = [r for r in observations if name is None or r["cohort"] == name]
            for k in ("value", "diversity", "narrative", "audience"):
                subset[k] = mean(r[k] for r in batch) if batch else None
            subset["adoptionRate"] = subset["adopted"] / len(batch) if batch else None
    deltas = [
        mean(r["score"] for r in rows if r["unit"] == key and r["arm"] == "candidate")
        - mean(r["score"] for r in rows if r["unit"] == key and r["arm"] == "baseline")
        for key in {r["unit"] for r in rows}
    ]
    metrics["pairedScoreRange"] = [min(deltas), max(deltas)] if deltas else None
    metrics["replay"] = replay(frozen)
    if any(r["issues"] for r in rows if r["arm"] == "candidate"):
        return "rejected", "候选出现事实、权利、隐私或权限问题", metrics
    if not metrics["replay"]["ok"]:
        return "insufficient", metrics["replay"]["reason"], metrics
    if metrics["spentFen"] > config["budgetFen"]:
        return "over_budget", "两组累计费用超过冻结预算", metrics
    if packets or any(r["issues"] for r in rows):
        return "insufficient", "配对不完整或基线存在硬错误", metrics
    if state == "passed":
        for cohort, b in metrics["baseline"]["byCohort"].items():
            c = metrics["candidate"]["byCohort"][cohort]
            if not (b["adopted"] and c["adopted"]):
                return "insufficient", f"{cohort} 缺少采用分母", metrics
            if any(
                c[k] < b[k]
                for k in ("adoptionRate", "firstPassRate", "meanBlindScore", "narrative", "audience")
            ):
                return "rejected", f"{cohort} 分组质量退化", metrics
    return state, reason, metrics
