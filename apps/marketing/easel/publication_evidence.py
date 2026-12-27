"""Local read-only clues for unresolved publication requests. No runner or recovery."""

from datetime import datetime, timezone
import re

from fastapi import HTTPException

from .operating_accounts import adapter_missing


DOUYIN_STATES = {
    "published": "当时显示已公开发表",
    "reviewing": "当时仍在审核",
    "scheduled": "当时已定时",
    "private": "当时仅自己可见",
    "deleted": "当时显示已删除",
    "prohibited": "当时显示受限",
    "unknown": "当时未能确认作品状态",
}


def _observed_at(value):
    try:
        if type(value) in (int, float) and value > 0:
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        if isinstance(value, str):
            at = datetime.fromisoformat(value)
            if at.tzinfo is not None:
                return at.astimezone(timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        pass
    return None


def douyin_access(directory, account):
    if adapter_missing("douyin"):
        return "未安装抖音回查适配器，已保留历史回执"
    generation = account["bindingGeneration"]
    try:
        directory.require_live_binding("douyin", account["accountId"], generation, "publish")
    except HTTPException:
        if directory.binding_status(account["accountId"], generation)["state"] == "expired":
            return "原绑定授权已过期"
        return "原绑定的身份或权限待核对"
    return None


def publication_evidence(item, *, named, blocked=None):
    """Project only allowlisted fields. An operation timestamp is not an observation time."""
    receipt = item.get("receipt")
    receipt = receipt if isinstance(receipt, dict) else {}
    observed = receipt.get("publicationObservation") or item.get("publicationObservation")
    value = observed if isinstance(observed, dict) and item["platform"] == "douyin" else {}
    work = value.get("workId")
    identity = isinstance(work, str) and bool(re.fullmatch(r"[0-9]{1,40}", work))
    state = value.get("status")
    label = DOUYIN_STATES.get(state) if isinstance(state, str) else None
    source = value.get("source") or receipt.get("source") or item.get("source")
    evidence = {
        "hasWorkId": identity,
        "observation": label or ("观测格式待核对" if observed else "未记录作品状态"),
        "observedAt": _observed_at(value.get("observedAt")),
        "source": "原作品读回" if source == "work-readback" else "原操作记录",
    }
    if not named:
        next_step = ("先核对原登录账号，再按作品号核对平台记录" if identity
                     else "先找回原账号和平台凭证，再按原操作编号核对")
    elif item["state"] != "unknown":
        next_step = "循原回执核对本地记录" if item["state"] == "remote_succeeded" else "核对原回执及实际作品"
    elif not identity:
        next_step = "先核对原平台凭证，补查作品号"
    elif blocked and blocked.startswith("未安装"):
        next_step = "请从原回执核对作品号并人工查证"
    elif blocked:
        next_step = "先核对原账号授权，再从原回执查回作品"
    else:
        next_step = "从原回执核对原作品，查询时仍需校验登录身份"
    evidence["next"] = next_step
    if named:
        evidence["access"] = blocked or "原绑定授权有效"
    return evidence
