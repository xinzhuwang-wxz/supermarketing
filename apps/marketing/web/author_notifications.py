"""Opt-in account reminders. Notifications never change approval or publication state."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
import json
import logging
from pathlib import Path
import re
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
import requests

from easel import skill_effects
from easel.file_lock import FileLock
from easel.harnesses.store import write_json
from easel.operating_accounts_api import token_digest
from easel.manual_publish import validate_work_link
from easel.recovery_fence import require_dispatch
from easel.scheduled_effects import offline_enabled
from web.manuscripts import ManuscriptAPI
from web.author_operations import guard_scope, selected_generation

notify = import_module("skills.builtin.skill-publish-notify.scripts.notify")
TZ = ZoneInfo("Asia/Shanghai")
LABELS = {"review": "待审核", "due": "到期待发布", "published": "已人工回填"}
CHANNELS = {
    "wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=",
    "dingtalk": "https://oapi.dingtalk.com/robot/send?access_token=",
}
logger = logging.getLogger(__name__)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0, default=0, strict=True)
    channel: Literal["wecom", "dingtalk"] = "wecom"
    enabled: StrictBool = False
    review: StrictBool = True
    due: StrictBool = True
    published: StrictBool = False
    custom: str = Field(
        default="本次发布已由运营回填，请核对作品反馈。", max_length=240
    )


class Change(Preferences):
    bindingGeneration: int = Field(default=0, ge=0, strict=True)
    confirmed: StrictBool = False
    clear: StrictBool = False
    webhook: str = Field(default="", max_length=600)
    secret: str = Field(default="", max_length=180)


def _directory(accounts) -> Path:
    # Outside both the downloadable outputs and the recoverable operations database.
    root = accounts.root.resolve()
    return (
        root.parent
        / ".author-notifications"
        / sha256(str(root).encode()).hexdigest()[:16]
    )


def _path(accounts, key):
    return _directory(accounts) / (str(UUID(key)) + ".json")


def _valid(channel, webhook, secret):
    prefix = CHANNELS[channel]
    return (
        webhook.startswith(prefix)
        and re.fullmatch(r"[a-zA-Z0-9_-]{8,256}", webhook[len(prefix) :]) is not None
        and (
            not secret
            or (
                channel == "dingtalk"
                and re.fullmatch(r"SEC[a-zA-Z0-9_-]{5,175}", secret)
            )
        )
    )


def _read(path):
    if not path.exists():
        return {"options": Preferences().model_dump(), "history": []}
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError
        result = json.loads(path.read_text(encoding="utf-8"))
        result["options"] = Preferences.model_validate(result["options"]).model_dump()
        if (
            not isinstance(result.get("history"), list)
            or not isinstance(result.get("handled", []), list)
            or any(not isinstance(key, str) for key in result.get("handled", []))
            or not isinstance(result.get("webhook", ""), str)
            or not isinstance(result.get("secret", ""), str)
            or type(result.get("generation")) is not int
            or type(result.get("since")) not in (int, float)
        ):
            raise ValueError
        return result
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(409, "本机通知设置无法读取，请核对私有配置") from None


def _save(accounts, key, change, selection):
    path = _path(accounts, key)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock(path.with_suffix(".lock")), accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        guard_scope(db, key, change.bindingGeneration, selection)
        old = _read(path)
        if old["options"]["revision"] != change.revision:
            raise HTTPException(409, "设置已变更，请刷新后重试")
        same_binding = old.get("generation", change.bindingGeneration) == change.bindingGeneration
        if change.enabled and (
            not change.confirmed
            or not any([change.review, change.due, change.published])
        ):
            raise HTTPException(422, "请确认开启通知，并至少选中一种提醒")
        if change.clear and change.enabled:
            raise HTTPException(422, "清除机器人前请关闭外发")
        keep = same_binding and not change.clear and old["options"]["channel"] == change.channel
        if not same_binding and old.get("webhook") and not (change.webhook or change.clear):
            raise HTTPException(409, "账号已重新绑定，请重新填写机器人地址或明确清除旧机器人")
        webhook = (
            ""
            if change.clear
            else change.webhook or (old.get("webhook", "") if keep else "")
        )
        secret = (
            ""
            if change.clear
            else change.secret
            or (old.get("secret", "") if keep and not change.webhook else "")
        )
        if (webhook or secret or change.enabled) and not _valid(
            change.channel, webhook, secret
        ):
            raise HTTPException(422, "请使用所选渠道的官方机器人地址，并核对签名设置")
        if change.enabled:
            require_dispatch(accounts.root)
        options = change.model_dump(include=set(Preferences.model_fields))
        options["revision"] += 1
        write_json(
            path,
            {
                "options": options,
                "generation": change.bindingGeneration,
                "webhook": webhook,
                "secret": secret,
                "history": old["history"][:20] if same_binding else [],
                "handled": old.get("handled", []) if same_binding else [],
                "since": datetime.now(timezone.utc).timestamp(),
            },
        )


def _events(account, items, now, custom):
    """Use the same current calendar projection as the editor, including cancellations."""
    key = account["accountId"]
    for source in items:
        if source.get("source") == "ops" and (source.get("metadata") or {}).get("bindingGeneration", 0) != account["bindingGeneration"]:
            continue
        rows = [
            v
            for v in source["variants"]
            if v["accountId"] == key and v["platform"] == account["platform"]
            and v.get("editorialGeneration", account["bindingGeneration"]) == account["bindingGeneration"]
        ]
        meta = source.get("metadata") or {}
        if (
            not rows
            and not source.get("manualPublication")
            and source["source"] == "ops"
            and meta.get("accountId") == key
            and meta.get("platform") == account["platform"]
        ):
            rows = [
                dict(
                    id=source["id"],
                    revision=1,
                    title=source["title"],
                    status="draft",
                    updatedAt=source["createdAt"],
                )
            ]
        for row in rows:
            link = ""
            if row.get("requestOnly") or (source.get("sourceBlock") and row["status"] != "published"):
                continue
            if row["status"] == "draft":
                event = "review"
                at = datetime.fromisoformat(row["updatedAt"])
                identity = f"{row['id']}.{row['revision']}"
            elif (
                row["status"] in {"scheduled", "handed_off"}
                and row.get("date")
                and row.get("time")
                and row.get("scheduleId")
            ):
                event = "due"
                at = datetime.fromisoformat(row["date"] + "T" + row["time"]).replace(
                    tzinfo=TZ
                )
                identity = f"{row['id']}.{row['scheduleId']}.{at.isoformat()}"
            elif row["status"] == "published" and row.get("receiptId"):
                event = "published"
                at = datetime.fromisoformat(row["updatedAt"])
                link = validate_work_link(account["platform"], row["url"])
                identity = row["receiptId"]
            else:
                continue
            if at > now:
                continue
            title = " ".join(row["title"].split())[:110]
            text = f"【{LABELS[event]}】{account['displayName']} · {title}"
            if event == "published":
                text += f"\n{custom}\n{link}"
            else:
                text += "\n请到 SuperMarketing 稿件工作室核对" + (
                    "并手动发布。" if event == "due" else "稿件。"
                )
            yield {
                "id": f"{key}.{event}.{identity}",
                "sourceId": source["id"],
                "variantId": row["id"] if row["id"] != source["id"] else "",
                "kind": event,
                "text": text,
                "time": at.timestamp(),
                "title": title,
                "link": link,
            }


def _deliver(channel, webhook, secret, text):
    """Reuse the publishing skill payload, signature and receipt format; forbid redirects."""
    if not _valid(channel, webhook, secret):
        return None
    url = webhook + (notify._dingtalk_sign(secret) if secret else "")
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                url,
                json=notify.build_payload(channel, text, None),
                timeout=(3, 5),
                allow_redirects=False,
            )
            if response.status_code == 200 and notify._is_ok(channel, response.text):
                return {"http_status": 200}
    except (requests.RequestException, ValueError, OSError):
        pass
    return None


def _view(accounts, web, key):
    account = accounts.get(key)
    config = _read(_path(accounts, key))
    changed = config.get("generation", account["bindingGeneration"]) != account["bindingGeneration"]
    options = config["options"]
    if changed:
        options = Preferences(revision=options["revision"]).model_dump()
    events = list(
        _events(
            account,
            ManuscriptAPI(web).list_manuscripts()["items"],
            datetime.now(TZ),
            options["custom"],
        )
    )
    return {
        "options": options,
        "bindingGeneration": account["bindingGeneration"],
        "bindingChanged": changed,
        "configured": not changed and bool(config.get("webhook")),
        "signed": not changed and bool(config.get("secret")),
        "paused": changed or offline_enabled(),
        "history": [] if changed else config["history"][:20],
        "items": sorted(events, key=lambda e: e["time"], reverse=True)[:30],
    }


def _tick(accounts, web):
    if offline_enabled() or not _directory(accounts).is_dir():
        return
    require_dispatch(accounts.root)
    now = datetime.now(TZ)
    items = None
    for account in accounts.list_accounts():
        key = account["accountId"]
        path = _path(accounts, key)
        if not path.exists():
            continue
        try:
            config = _read(path)
        except HTTPException:
            logger.warning("此账号的通知设置无法读取，已跳过该账号。")
            continue
        options = config["options"]
        if (
            not options["enabled"]
            or account["bindingGeneration"] != config["generation"]
        ):
            continue
        if items is None:
            items = ManuscriptAPI(web).list_manuscripts()["items"]
        seen = set(config.get("handled", []))
        for event in _events(account, items, now, options["custom"]):
            if (
                event["id"] in seen
                or not options[event["kind"]]
                or event["time"] < config["since"]
            ):
                continue
            with FileLock(path.with_suffix(".lock")):
                latest = _read(path)
                if (
                    latest["options"] != options
                    or accounts.get(key)["bindingGeneration"] != latest["generation"]
                ):
                    break
                if event["id"] in latest.get("handled", []):
                    continue
                if not _valid(options["channel"], latest["webhook"], latest["secret"]):
                    break
                require_dispatch(accounts.root)
                current = ManuscriptAPI(web).get_manuscript(event["sourceId"])
                if event not in _events(account, [current], now, options["custom"]):
                    continue
                def dispatch():
                    require_dispatch(accounts.root)
                    if offline_enabled() or accounts.get(key)["bindingGeneration"] != latest["generation"]:
                        return None
                    return _deliver(options["channel"], latest["webhook"], latest["secret"], event["text"])

                record = skill_effects.execute(
                    "notification",
                    [options["channel"], latest["webhook"], event["text"]],
                    event["id"],
                    dispatch,
                )
                if record["state"] == "prepared":
                    continue
                latest.setdefault("handled", []).append(event["id"])
                latest["history"] = [
                    {
                        "id": event["id"],
                        "at": now.isoformat(),
                        "kind": event["kind"],
                        "success": record["state"] in ("remote_succeeded", "success"),
                    },
                    *latest["history"][:19],
                ]
                write_json(path, latest)


def routes(accounts, web):
    async def monitor():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(_tick, accounts, web)
            except Exception:
                logger.warning("群通知检查暂停，请核对本机授权、稿件及机器人配置。")

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(monitor())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    router = APIRouter(prefix="/api/author-notifications", lifespan=lifespan)

    @router.get("/{account_id}")
    def view(account_id: UUID, request: Request, bindingGeneration: int | None = None):
        key = str(account_id)
        generation = selected_generation(accounts, key, request, bindingGeneration)
        result = _view(accounts, web, key)
        selected_generation(accounts, key, request, generation)
        return result

    @router.put("/{account_id}")
    async def update(account_id: UUID, request: Request):
        if not web._loopback_peer(request):
            raise HTTPException(403, "通知设置仅允许在本机修改")
        await asyncio.to_thread(selected_generation, accounts, str(account_id), request)
        try:
            change = Change.model_validate_json(await request.body())
        except ValueError:
            # FastAPI's automatic validation would echo rejected webhook fields.
            raise HTTPException(422, "通知设置格式不正确，请核对后重试") from None
        await asyncio.to_thread(_save, accounts, str(account_id), change, token_digest(request))
        return await asyncio.to_thread(view, account_id, request, change.bindingGeneration)

    return router
