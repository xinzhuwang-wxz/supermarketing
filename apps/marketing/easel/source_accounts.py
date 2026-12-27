"""Account source preferences and eligibility over existing operating grants.

No platform sessions or credentials are returned. Consumers must recheck their
chosen binding and live identity immediately before a collection.
"""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


_ALIASES = {
    "x": "twitter-x",
    "twitter": "twitter-x",
    "xhs": "xiaohongshu",
    "小红书": "xiaohongshu",
    "抖音": "douyin",
    "公众号": "wechat-oa",
}
_BLOCKED = {
    "unbound": "尚未绑定经营账号",
    "missing": "本机授权已移除",
    "expired": "采集授权已过期",
    "unavailable": "无法确认本机绑定及授权",
    "changed": "绑定主体已更换，请重新绑定",
    "simulation": "本地模拟账号无法采集真实数据",
}


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["off", "collect", "shared"]
    preferred: bool = False
    revision: int = Field(ge=0)
    generation: int = Field(ge=0)
    opencliProfile: str | None = Field(
        default=None, pattern=r"^(?:[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127})?$"
    )


def _platform(name):
    key = name.strip().lower()
    return _ALIASES.get(key, key)


def _settings(directory):
    with directory.db() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_choice'"
        ).fetchone():
            return {}
        return {
            row["account"]: dict(row)
            for row in db.execute("SELECT * FROM source_choice")
        }


def require_publish_allowed(directory, account_id):
    """A collection-only account must not be used to initiate outgoing operations."""
    if account_id:
        with directory.db() as db:
            directory.require_publish_allowed(db, account_id)


def _account(directory, account, choice, check_live):
    key = account["accountId"]
    generation = account["bindingGeneration"]
    role = choice.get("role", "off")
    reason = ""
    state = "unavailable"
    try:
        status = directory.binding_status(key, generation)
        state = status["state"]
        if role not in ("off", "collect", "shared"):
            reason = "采集用途无效，请重新确认"
        elif state != "authentication":
            reason = _BLOCKED.get(state, "无法核对授权")
        elif not {"identity", "collect"}.issubset(status["actions"]):
            reason = "缺少采集授权或身份核验权限"
        elif role != "off" and choice.get("generation") != generation:
            reason = "绑定已更新，请在本账号重新确认采集用途"
        else:
            context = directory.resolve(key, generation, "collect")
            if (
                context.mode != "authentication"
                or context.subject != account["subject"]
            ):
                reason = "绑定身份已变更，请刷新"
            elif directory.resolve(key, generation, "identity") != context:
                reason = "身份核验与采集绑定不一致"
            elif check_live:
                check_live(context)
                if (
                    directory.resolve(key, generation, "collect") != context
                    or directory.resolve(key, generation, "identity") != context
                ):
                    reason = "核对期间绑定已变化，请刷新"
    except HTTPException as exc:
        reason = (
            str(exc.detail)
            if exc.status_code in (403, 404, 409)
            else "暂时无法核对采集权限"
        )
    except (OSError, ValueError, KeyError, TypeError):
        reason = "本机授权目录不可用"
    eligible = not reason and role != "off"
    return {
        "accountId": key,
        "platform": _platform(account["platform"]),
        "displayName": account["displayName"],
        **({"labelHint": " · ".join(filter(None, (
            account["overview"].get("positioning") or account["overview"].get("brand"),
            account["overview"].get("group"),
        )))} if account.get("overview") else {}),
        "subject": account["subject"],
        "generation": generation,
        "mode": state,
        "role": role,
        "preferred": bool(choice.get("preferred", False)),
        "revision": choice.get("revision", 0),
        "eligible": eligible,
        "reason": reason
        or ("授权可用，采集时仍需核对登录与身份" if eligible else "未加入采集池"),
        "source": "经营账号绑定" if account["bound"] else "未绑定",
        "opencliProfile": choice.get("opencli_profile", ""),
    }


def _candidates(directory, platform=None, check_live=None, *, captions=False):
    settings = _settings(directory)
    rows = [
        _account(directory, row, settings.get(row["accountId"], {}), check_live)
        for row in (directory.list_accounts(overview=True) if captions else directory.list_accounts())
        if platform is None or _platform(row["platform"]) == platform
    ]
    # Grant checks can run independently of preference edits. Do not mix
    # the earlier preference with a newer account selection.
    current = _settings(directory)
    if settings != current:
        raise HTTPException(409, "采集账号设置已变化，请刷新后重新核对")
    return rows


def _resolve(platform, rows):
    candidates = [row for row in rows if row["platform"] == platform]
    eligible = sorted(
        (row for row in candidates if row["eligible"]),
        key=lambda row: not row["preferred"],
    )
    selected = eligible[0] if eligible else None
    reason = (
        "已选择优先账号"
        if selected and selected["preferred"]
        else "已选择首个符合采集条件的账号"
    )
    if not selected:
        reason = "此平台没有经营账号" if not candidates else "没有可用的采集账号"
        if candidates:
            reason += "。" + "、".join(
                dict.fromkeys(row["reason"] for row in candidates)
            )
    unavailable_profiles = list(
        dict.fromkeys(
            row["opencliProfile"]
            for row in candidates
            if not row["eligible"] and row["opencliProfile"]
        )
    )
    return {
        "platform": platform,
        "selected": selected,
        "candidates": eligible,
        "unavailableProfiles": unavailable_profiles,
        "reason": reason,
    }


def select_source_account(directory, platform, check_live=None, *, radar=False):
    """Read the preferred, otherwise first authorized, pinned generation for a platform."""
    platform = _platform(platform)
    rows = _candidates(directory, platform, check_live)
    result = _resolve(platform, rows)
    if radar:
        # An explicit preference is not permission to use a different browser if it expires.
        result["configured"] = any(
            row["revision"] or row["role"] != "off" for row in rows
        )
        if any(row["preferred"] and not row["eligible"] for row in rows):
            result.update(
                selected=None, reason="优先采集账号不可用，请先核对绑定及授权"
            )
    return result


def source_overview(directory, check_live=None):
    rows = _candidates(directory, check_live=check_live, captions=True)
    return {
        "accounts": rows,
        "choices": [
            _resolve(platform, rows)
            for platform in dict.fromkeys(row["platform"] for row in rows)
        ],
    }


def collector_route(directory, platform, check_live, *, local):
    result = select_source_account(directory, platform, check_live, radar=True)
    selected = result["selected"]
    if selected:
        return {
            k: selected[k]
            for k in ("accountId", "generation", "revision", "role", "displayName")
        }
    if local and not result["configured"]:
        return {"role": "legacy"}
    return {"role": "blocked", "reason": result["reason"]}


def confirmed_collector(directory, platform, pin, check_live):
    """A saved preference never substitutes for the current authorization."""
    current = collector_route(directory, platform, check_live, local=False)
    if (
        not pin
        or current["role"] not in ("collect", "shared")
        or current != pin
        or type(pin["generation"]) is not int
        or type(pin["revision"]) is not int
    ):
        raise HTTPException(409, "采集来源或授权已变化，请在雷达设置中重新核对来源")
    binding = directory.require_live_binding(
        _platform(platform), pin["accountId"], pin["generation"], "collect"
    )
    if directory.resolve(pin["accountId"], pin["generation"], "identity") != binding:
        raise HTTPException(409, "采集账号身份已变化")
    return binding


def save_choice(directory, session_handle, key, choice):
    if choice.preferred and choice.role == "off":
        raise HTTPException(422, "请先加入采集池，再设为优先账号")
    with directory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS source_choice(
            account TEXT PRIMARY KEY REFERENCES account(id),role TEXT NOT NULL,
            preferred INTEGER NOT NULL,generation INTEGER NOT NULL,revision INTEGER NOT NULL,
            opencli_profile TEXT NOT NULL DEFAULT '')""")
        if "opencli_profile" not in {
            column["name"] for column in db.execute("PRAGMA table_info(source_choice)")
        }:
            db.execute(
                "ALTER TABLE source_choice ADD COLUMN opencli_profile TEXT NOT NULL DEFAULT ''"
            )
        account = db.execute(
            """SELECT a.platform,a.generation FROM account a
                           JOIN account_session s ON s.account_id=a.id WHERE a.id=? AND s.handle=?""",
            (key, session_handle),
        ).fetchone()
        if not account or account["generation"] != choice.generation:
            raise HTTPException(409, "当前账号或绑定已变化，请刷新后再保存")
        old = db.execute(
            "SELECT revision,opencli_profile FROM source_choice WHERE account=?", (key,)
        ).fetchone()
        if choice.revision != (old[0] if old else 0):
            raise HTTPException(409, "采集设置已变化，请刷新后重试")
        if choice.preferred:
            peers = [
                r["id"]
                for r in db.execute(
                    "SELECT id,platform FROM account WHERE id<>?", (key,)
                )
                if _platform(r["platform"]) == _platform(account["platform"])
            ]
            db.executemany(
                "UPDATE source_choice SET preferred=0,revision=revision+1 WHERE account=? AND preferred=1",
                ((peer,) for peer in peers),
            )
        db.execute(
            """INSERT OR REPLACE INTO source_choice
                (account, role, preferred, generation, revision, opencli_profile) VALUES(?,?,?,?,?,?)""",
            (
                key,
                choice.role,
                choice.preferred,
                choice.generation,
                choice.revision + 1,
                choice.opencliProfile
                if choice.opencliProfile is not None
                else (old["opencli_profile"] if old else ""),
            ),
        )
    return {"accountId": key, "revision": choice.revision + 1}
