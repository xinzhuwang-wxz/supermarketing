"""Read-only schedule projections. Expected slots never count as DSH receipts."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import editorial_flow_budget as budget, editorial_flow_cost as cost


def sources(config, definition):
    keys = set(config["sources"])
    if definition and definition["activeVersion"]:
        snapshot = definition["versions"][definition["activeVersion"] - 1]
        for pin in snapshot["nodes"].values():
            if pin["kind"] != "editorial.collect":
                continue
            feed = pin["config"].get("feed")
            if feed:
                keys.add(feed)
            groups = config["inputs"].get("stories", [])
            for group in [config["inputs"], *(groups if isinstance(groups, list) else [])]:
                if isinstance(group, dict) and isinstance(group.get("sources"), list):
                    for source in group["sources"]:
                        if isinstance(source, dict):
                            name = source.get("sourceKey", feed or "sources")
                            if isinstance(name, str) and name:
                                keys.add(name)
    return sorted(keys)


def forecast(data, definition, cutoff):
    config = data["config"]
    if not config["enabled"] or data["pending"] or not definition:
        return None
    zone = ZoneInfo(config["timeZone"])
    after = datetime.fromisoformat(config["after"])
    today = cutoff.astimezone(zone).date()
    captured = {
        (d["scheduleId"], datetime.fromisoformat(d["scheduledAt"])): row["id"]
        for row in data["rounds"]
        if row["bindingGeneration"] == data["generation"]
        for d in row["deliveries"]
    }
    recent, future = [], []
    for offset in range(-6, 3):
        day = today + timedelta(days=offset)
        for rule in config["rules"]:
            local = datetime.combine(day, time.fromisoformat(rule["time"]), zone)
            slot = local.astimezone(timezone.utc)
            # A missing wall time is skipped and an overlapping hour is admitted once.
            if slot.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None) or slot <= after:
                continue
            if slot > cutoff:
                future.append(slot)
                continue
            recent.append(
                dict(
                    scheduledAt=slot.isoformat(),
                    time=rule["time"],
                    roundId=captured.get((rule.get("id"), slot)),
                )
            )
    earliest = min(future).isoformat() if future else None
    return dict(
        nextSlot=earliest,
        slots=recent[::-1],
        since=max(after, datetime.combine(today - timedelta(days=6), time.min, zone)).isoformat(),
        windows=[
            dict(
                source=key,
                start=data["cursors"].get(key, config["startAt"]),
                confirmed=key in data["cursors"],
            )
            for key in sources(config, definition)
        ],
    )


def charges(ctx, rounds):
    """Only project cost evidence belonging to the same grant and recorded round."""
    eligible = {
        (r.get("grantId"), r["runId"]): r["id"]
        for r in rounds
        if r["bindingGeneration"] == ctx["bindingGeneration"] and r.get("grantId") and r["runId"]
    }
    if not eligible:
        return {}
    ledger = budget._read(ctx)
    costs = cost.projection(ctx)
    result = {}
    for request, call in ledger.get("calls", {}).items():
        grant = ledger.get("grants", {}).get(call["grantId"])
        key = eligible.get((call["grantId"], call["runId"]))
        if (
            not key
            or not grant
            or any(grant["scope"].get(k) != ctx[k] for k in ("accountId", "flowId", "bindingGeneration"))
        ):
            continue
        result.setdefault(key, []).append(
            dict(
                requestId=request,
                admittedAt=call.get("admittedAt"),
                receivedAt=call.get("receivedAt"),
                **cost.details(costs, request, call["runId"]),
            )
        )
    return result
