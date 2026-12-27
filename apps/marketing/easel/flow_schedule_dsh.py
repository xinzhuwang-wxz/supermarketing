"""Own only explicitly enabled local DSH clock sessions; inbox receipts never imply business success."""

import asyncio
import os
from pathlib import Path
import json

from fastapi import HTTPException

from .harnesses.dsh import _Peer
from .harnesses.base import HarnessError
from .skills_flow.graph import require

PRESET = "marketing-flow-clock"


def receiver_ready():
    """Only the dedicated clock preset loaded by this marketing launcher can be armed."""
    root = os.getenv("DSH_HOME")
    if not root or not os.getenv("SUPERMARKETING_DSH_URL"):
        return False
    path = Path(root).parent / "marketing-plugins.patch.json"
    plugin = (Path(__file__).resolve().parents[1] / "dsh/flow-clock.mjs").as_uri()
    try:
        return any(
            entry.get("config", {}).get("id") == PRESET
            and entry["config"].get("plugins") == [{"id": PRESET, "name": plugin}]
            for patch in json.loads(path.read_text(encoding="utf-8"))
            for entry in patch.get("insert", [])
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def prompt(rule):
    # A previous adapter used a model-backed session. Only pause that exact task.
    prefix = (
        "SuperMarketing 工作流定时信号 "
        if rule.get("receiver") == PRESET
        else "仅回复收到，不执行任何动作。SuperMarketing 待审内容定时信号 "
    )
    return prefix + rule["marker"]


def validate_rule(task, rule, session):
    require(
        task.get("kind") == "daily"
        and task.get("timeZone") == rule["timeZone"]
        and task.get("time") == rule["time"] + ":00.000"
        and task.get("prompt") == prompt(rule)
        and task.get("target") == {"kind": "session", "sessionId": session}
        and task.get("id")
        and (not rule.get("id") or task["id"] == rule["id"])
        and task.get("status") in ("active", "paused"),
        "DSH 规则已被修改或移除，请先核对原任务",
        409,
    )


async def _sync(state, action, persist):
    """On retry recover task creation by an opaque marker before admitting a new write."""
    config = state["config"]
    require(
        action == "pause"
        or (
            receiver_ready()
            and config.get("receiver") == PRESET
            and all(rule.get("receiver") == PRESET for rule in config["rules"])
        ),
        "当前宿主或原规则缺少专用调度收件箱，请暂停旧任务并重新保存设置",
        409,
    )
    async with _Peer(dict(os.environ), interactions="none", connect_timeout=3, auth_timeout=5) as peer:

        async def call(method, body):
            return await asyncio.wait_for(peer.call(method, {"request": body}), 10)

        if action == "enable":
            if not config.get("session"):
                created = await call(
                    "session/create", {"cwd": str(Path(os.environ["DSH_HOME"]).parent), "agentPreset": PRESET}
                )
                require(
                    created.get("agentPreset") == PRESET and created.get("sessionId"),
                    "DSH 缺少禁用工具的定时预设",
                    409,
                )
                config["session"] = created["sessionId"]
                persist()
        deliveries = []
        session = config.get("session")
        for rule in config["rules"]:
            if rule.get("id"):
                task = await call("schedule/view", {"id": rule["id"]})
            else:
                rows = await asyncio.wait_for(peer.call("schedule/catalog", {}), 10)
                matching = [row for row in rows if row["prompt"] == prompt(rule)]
                require(len(matching) <= 1, "发现重复调度记录，请先核对 DSH 任务", 409)
                if matching:
                    task = matching[0]
                elif action == "enable":
                    task = await call(
                        "schedule/create",
                        {
                            "title": "工作流定时信号 " + rule["time"],
                            "prompt": prompt(rule),
                            "target": {"kind": "session", "sessionId": session},
                            "timing": {
                                "kind": "daily",
                                "daily": {
                                    "time": rule["time"] + ":00",
                                    "time_zone": rule["timeZone"],
                                },
                            },
                        },
                    )
                else:
                    require(action == "pause", "原调度任务尚未确认，请重新核对", 409)
                    continue
            validate_rule(task, rule, session)
            rule["id"] = task["id"]
            persist()
            if action in ("pause", "enable") and (task["status"] == "active") != (action == "enable"):
                task = await call(
                    "schedule/edit",
                    {
                        "id": rule["id"],
                        "action": "update",
                        "expectedUpdatedAt": task.get("updatedAt"),
                        "patch": {"active": action == "enable"},
                    },
                )
                validate_rule(task, rule, session)
            require(
                task["status"] == ("paused" if action == "pause" else "active"),
                "DSH 任务状态已变化，请重新核对",
                409,
            )
            rule.update(status=task["status"], nextAt=task.get("scheduledAt"))
            persist()
            if action != "poll":
                continue
            seen_cursors = set()
            request = {"id": rule["id"], "limit": 100}
            while True:
                page = await call("schedule/history", request)
                require(
                    page["id"] == rule["id"] and isinstance(page.get("records"), list),
                    "DSH 调度回执暂不可读",
                    503,
                )
                for row in page["records"]:
                    if row["targetSessionId"] == session and row.get("prompt") == prompt(rule):
                        deliveries.append(
                            dict(
                                scheduleId=rule["id"],
                                scheduledAt=row["scheduledAt"],
                                deliveredAt=row["deliveredAt"],
                                messageId=row["messageId"],
                            )
                        )
                if not page.get("nextBefore"):
                    break
                require(page["nextBefore"] not in seen_cursors, "DSH 回执翻页异常", 503)
                seen_cursors.add(page["nextBefore"])
                request["before"] = page["nextBefore"]
        return deliveries


def sync(state, action, persist):
    try:
        return asyncio.run(_sync(state, action, persist))
    except (HarnessError, OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
        raise HTTPException(503, "DSH 同步未确认，请核对本机服务并沿用原请求查回") from None


async def _confirmed(session, request_id, after):
    # Editorial requests use a fresh, tool-free session. Only inspect event ownership and completion.
    async with _Peer(dict(os.environ), interactions="none", connect_timeout=3, auth_timeout=5) as peer:
        page = await peer.call(
            "session/events",
            {
                "request": {
                    "address": {"kind": "session", "sessionId": session},
                    "maxMessages": 64,
                }
            },
        )
    events = [r["event"] for r in page["records"] if "event" in r and r["event"]["seq"] > after]
    cursor = after
    turn = None
    owned = answered = False
    for event in sorted(events, key=lambda item: item["seq"]):
        cursor += 1
        if event["seq"] != cursor:
            return False
        kind, data = event["type"], event["data"]
        if kind == "turn/start":
            if turn is not None:
                return False
            turn = data["turn"]
        elif kind == "user/message":
            source = data.get("source", {})
            if turn is None or not isinstance(source, dict):
                return False
            # DSH logs its own context alongside the user's prompt. It carries
            # no RPC identity and cannot establish ownership of the response.
            if source.get("kind") == "runtime-context" and "rpcId" not in source:
                continue
            # Older receipts identify the user by rpcId alone.
            if owned or source.get("kind", "user") != "user" or source.get("rpcId") != request_id:
                return False
            owned = True
        elif owned and data.get("turn") == turn:
            if kind == "assistant/message" and not data.get("interrupted"):
                answered = True
            elif kind == "turn/end":
                return answered and data["reason"]["kind"] == "completed"
    return False


def confirm_response(session, request_id, after):
    try:
        completed = asyncio.run(asyncio.wait_for(_confirmed(session, request_id, after), 15))
    except (HarnessError, OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
        raise HTTPException(503, "暂时无法核对 DSH 原会话，请检查本机连接后再查回") from None
    require(completed, "原请求仍未确认，请保留原记录，稍后再查回", 409)
