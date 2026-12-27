"""Read one admitted DSH turn. No prompt submission, result settlement or replay of content."""

import asyncio
import os
import re

from fastapi import HTTPException

from . import flow_schedule_dsh as host
from .editorial_flow_runtime import ARK_MODEL
from .harnesses.base import HarnessError
from .skills_flow.graph import SECRET_VALUE, require


def count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def reference(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value)
        and not SECRET_VALUE.search(value)
        and not value.lower().startswith(("sk-", "bearer", "token", "secret"))
    )


def _attempt(data, interrupted):
    source = data.get("message", {}).get("source", {})
    if source:
        require(
            f"{source.get('provider')}/{source.get('model')}" == ARK_MODEL,
            "原回复的模型与采编路由不一致",
            409,
        )
    response = source.get("replayState", {}).get("response", {}).get("responseId")
    samples = [
        part["chunk"]["usage"]
        for part in data.get("stream", [])
        if part.get("chunk", {}).get("type") == "usage"
    ]
    usage = data.get("usage") or (samples[-1] if samples else {})
    require(not samples or samples[-1] == usage, "原回复与用量流不一致", 409)
    numbers = {}
    for key in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "totalTokens"):
        if key in usage:
            require(count(usage[key]), "原用量记录异常", 409)
            numbers[key] = usage[key]
    if "totalTokens" in numbers:
        known = sum(v for k, v in numbers.items() if k != "totalTokens")
        require(
            known <= numbers["totalTokens"] and (len(numbers) < 5 or known == numbers["totalTokens"]),
            "原用量合计不一致",
            409,
        )
    return dict(interrupted=interrupted, responseId=response if reference(response) else None, **numbers)


def extract(records, pending):
    cursor, turn, owned = pending["after_seq"], None, False
    attempts = []
    events = [r["event"] for r in records if "event" in r and r["event"]["seq"] > cursor]
    for event in sorted(events, key=lambda item: item["seq"]):
        cursor += 1
        require(event["seq"] == cursor, "原会话记录有缺口", 409)
        kind, data = event["type"], event["data"]
        if kind == "turn/start":
            require(turn is None and count(data["turn"]), "原轮次不唯一", 409)
            turn = data["turn"]
        elif kind == "user/message":
            source = data["source"]
            if source.get("kind") == "runtime-context" and "rpcId" not in source:
                continue
            require(
                not owned
                and turn is not None
                and source.get("kind", "user") == "user"
                and source.get("rpcId") == pending["request_id"],
                "会话与原调用不符",
                409,
            )
            owned = True
        elif kind in ("assistant/message", "assistant/attempt", "turn/end"):
            require(owned and data["turn"] == turn, "原轮次不符", 409)
            if kind == "turn/end":
                reason = data["reason"]["kind"]
                return dict(
                    turn=turn,
                    attempts=attempts,
                    status=reason if reason in ("aborted", "completed", "max-tokens") else "interrupted",
                )
            attempts.append(_attempt(data, kind == "assistant/attempt" or bool(data.get("interrupted"))))
    raise HTTPException(409, "原轮结束记录缺失，请稍后查回")


async def _lookup(pending):
    async with host._Peer(dict(os.environ), interactions="none", connect_timeout=3, auth_timeout=5) as peer:
        page = await peer.call(
            "session/events",
            {
                "request": {
                    "address": {"kind": "session", "sessionId": pending["native_id"]},
                    "maxMessages": 64,
                }
            },
        )
    return extract(page["records"], pending)


def observe(pending):
    try:
        return asyncio.run(asyncio.wait_for(_lookup(pending), 15))
    except (HarnessError, OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
        raise HTTPException(503, "原会话用量暂不可读，请核对本机服务和原轮记录") from None
