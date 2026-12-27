"""Read-only work-window projection. Only persisted observations can close a gap."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from .feedback_observations import METRICS, checksum, utc


def duration_hours(value, unit):
    return int(value) * (24 if unit.lower() in ("天", "日", "d") else 1)


def plan(policy):
    measurement = policy.get("measurement") or ""
    reconcile = policy.get("reconcile") or ""
    duration = r"(?<![\d.])([1-9]\d{0,3})\s*(小时|天|日|h|d)"
    # Window lengths belong to measurement. A retry, lookback or budget is not a window.
    durations = re.findall(r"(?<![\d.])([1-9]\d{0,3}(?:\s*[、/和]\s*[1-9]\d{0,3})*)\s*(小时|天|日|h|d)", measurement, re.I)
    windows = sorted({duration_hours(n, unit) for group, unit in durations for n in re.findall(r"\d+", group)})
    metrics = [key for key, definition in METRICS.items() if key != "followers"
               and (definition["name"] in measurement or key in measurement)]
    delay = re.search(r"(?:允许延迟|采集延迟|宽限)\s*[:：]?\s*" + duration, reconcile, re.I)
    zone = re.search(r"(?:时区|timeZone)\s*[:：=]?\s*([A-Za-z_]+(?:/[A-Za-z_+-]+)*)", measurement + " " + reconcile)
    timezone_name = zone[1] if zone else "UTC"
    try:
        ZoneInfo(timezone_name)
    except (ValueError, OSError, ZoneInfoNotFoundError):
        timezone_name = "UTC"
    return {
        "hours": windows or [24, 168],
        "metrics": metrics or ["views"],
        "defaultHours": not windows,
        "defaultMetric": not metrics,
        "definitions": {k: METRICS[k] for k in metrics or ["views"]},
        "feedbackMode": policy.get("feedbackMode", ""),
        "delayHours": duration_hours(*delay.groups()) if delay else 0,
        "policyVersion": policy.get("version"),
        "timezone": timezone_name,
        "unknownZone": zone[1] if zone and timezone_name != zone[1] else None,
    }


def freeze_plan(directory, account):
    from .feedback_inbox import policy

    with directory.db() as db:
        return plan(policy(db, account))


def historical_plan(snapshot):
    # No account activation timestamp is available for clocks created by older builds.
    return snapshot or {**plan({}), "legacy": True}


def instant(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value)
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except (ValueError, OverflowError):
        return None


def reading(metric, row, end, deadline, now):
    result = {"metric": metric, "issue": "尚未入账"}
    if row:
        observed = instant(row["observedAt"])
        received = instant(row["sourceReceivedAt"] or row["recordedAt"])
        result.update({key: row[key] for key in (
            "eventId", "revision", "publicationId", "value", "denominatorValue",
            "observedAt", "sourceReceivedAt", "recordedAt", "source",
        )})
        result["late"] = bool(received and received > deadline)
        if not observed or observed < end:
            result["issue"] = "观察早于窗口截止"
        elif observed > now or (received and received > now):
            result["issue"] = "观察或接收时刻在未来"
        elif row["value"] is None:
            result["issue"] = row["missingReason"] or "来源缺值"
        elif metric == "engagement_rate" and not row["denominatorValue"]:
            result["issue"] = "曝光分母为零" if row["denominatorValue"] == 0 else "缺少曝光分母"
        else:
            result["issue"] = ""
    return result


def verify_window(store, db, account, generation, task_id, req):
    """Check the effective clock inside the observation write transaction."""
    if generation is None or req.scope != "work":
        raise HTTPException(409, "请从原账号的作品窗口录入")
    pub = store.publication(db, account, req.publicationId)
    row = db.execute(
        "SELECT body FROM feedback_publication_time "
        "WHERE account=? AND subject=? ORDER BY revision DESC LIMIT 1", (account, store.time_key(pub)),
    ).fetchone()
    demo = pub["source"] == "simulation"
    clock = json.loads(row[0]) if row else {} if demo else pub
    settings = historical_plan(clock.get("windowPlan"))
    start = instant(clock.get("publishedAt"))
    if settings["definitions"].get(req.metric) != METRICS.get(req.metric):
        raise HTTPException(409, "当前指标定义与原作品不一致，请核对冻结口径")
    hours = (req.windowEnd - req.windowStart) / timedelta(hours=1)
    identity = [account, generation, demo, pub["publicationId"] if demo else pub.get("deliveryId") or pub["publicationId"]]
    if (pub.get("bindingGeneration") != generation or demo != (req.source == "simulation")
            or start != req.windowStart or req.metric not in settings["metrics"] or hours not in settings["hours"]
            or checksum([*identity, utc(start), int(hours)]) != task_id):
        raise HTTPException(409, "发表时间、账号或度量窗口已变更，请刷新对账后核对原作品")
    now = datetime.now(timezone.utc)
    if req.windowEnd > now or req.observedAt < req.windowEnd or req.observedAt > now or (
            req.sourceReceivedAt and req.sourceReceivedAt > now):
        raise HTTPException(409, "请按已结束的窗口填写实际观察与接收时间")
    if req.value is None and not req.missingReason:
        raise HTTPException(422, "请填写读数或缺失原因，真实零值请填 0")


def project(calendar, generation, policy, *, now=None):
    now = now or datetime.now(timezone.utc)
    current = plan(policy)
    plans = {}
    works = {}
    subjects = {}
    for demo, group in ((False, "publications"), (True, "simulations")):
        for pub in calendar[group]:
            if pub["bindingGeneration"] != generation:
                continue
            key = (demo, pub["publicationId"] if demo else pub["deliveryId"] or pub["publicationId"])
            subjects[pub["publicationId"]] = key
            # One real delivery can have several immutable editorial snapshots.
            if key not in works or (pub.get("observedAt") or "") > (works[key].get("observedAt") or ""):
                works[key] = pub

    latest = {}
    for row in calendar["observations"]:
        subject = subjects.get(row["publicationId"])
        if not subject or row["scope"] != "work":
            continue
        demo = subject[0]
        if not demo and (row["source"] == "simulation" or row["observationBasis"] == "simulation"):
            continue
        key = (subject, instant(row["windowStart"]), instant(row["windowEnd"]), row["metric"])
        if key not in latest or row["revision"] > latest[key]["revision"]:
            latest[key] = row

    items = []
    for subject, pub in works.items():
        demo = subject[0]
        base = {field: pub[field] for field in ("publicationId", "actualTitle", "operationId", "versionId")}
        base["simulation"] = demo
        start = instant(pub.get("simulatedAt" if demo else "publishedAt"))
        identity = [pub["accountId"], generation, *subject]
        if not start or start > now:
            items.append(dict(base, taskId=checksum(identity), state="clock", readings=[]))
            continue
        settings = historical_plan(pub.get("windowPlan"))
        base["planId"] = checksum(settings)
        plans[base["planId"]] = settings
        for hours in settings["hours"]:
            end = start + timedelta(hours=hours)
            deadline = end + timedelta(hours=settings["delayHours"])
            rows = [reading(metric, latest.get((subject, start, end, metric)), end, deadline, now)
                    for metric in settings["metrics"]]
            state = "scheduled" if now < end else "pending" if any(r["issue"] for r in rows) else "done"
            items.append(dict(base, taskId=checksum([*identity, utc(start), hours]),
                              hours=hours, windowStart=utc(start), windowEnd=utc(end), deadline=utc(deadline),
                              state=state, overdue=state == "pending" and now > deadline, readings=rows))

    items.sort(key=lambda entry: (entry.get("windowEnd", ""), entry["taskId"]))
    return {
        **current, "asOf": utc(now), "items": items, "plans": plans,
        "counts": dict(Counter(item["state"] for item in items if not item["simulation"])),
        "simulationCounts": dict(Counter(item["state"] for item in items if item["simulation"])),
    }
