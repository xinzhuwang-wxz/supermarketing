"""Read-only observations of an existing named MP browser-draft acknowledgement."""
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json
from .publish_operations import verified_payload


MESSAGES = {
    "unchecked": "原存稿已成功，尚未在本次授权下核实近况。",
    "present": "草稿箱仍有原草稿号。未打开编辑器，正文及图片未核对。",
    "changed": "草稿箱仍有原草稿号，当前标题与存稿时不同。",
    "published": "原草稿号已匹配。发表时间取平台发表记录创建时间，公开访问情况未核实。",
    "sent": "发送记录已匹配。公开发表和当前访问情况未核实。",
    "deleted": "原草稿有成功发表记录，后台已标记该作品删除。",
    "not_found": "本次查看的草稿和发表记录中未找到原草稿号，去向待核实。",
    "unconfirmed": "未能从当前公众号后台确认原草稿去向，原存稿回执保留。",
}


FAILURES = {
    "profile": "本代公众号浏览器资料不可用。",
    "busy": "公众号后台会话正在使用中，请稍后核实。",
    "browser": "无法启动本代公众号浏览器。",
    "session": "未能确认当前公众号后台会话。",
    "identity": "无法核实当前公众号主体。",
    "drafts": "未能读取草稿箱列表。",
    "draft_id": "草稿箱未提供可唯一核对的草稿编号。",
    "publications": "未能读取发表记录。",
    "publication_id": "部分发表记录缺少可唯一核对的草稿编号或发表状态。",
    "sent_hint": "旧版发送记录引用了原草稿号，尚未核实发表结果。",
    "recheck": "读取后无法再次确认公众号主体。",
    "timeout": "读取公众号后台超时。",
    "runner": "本机核实程序未返回有效结果。",
}


@dataclass(frozen=True)
class Target:
    operation: str
    account: str
    original_generation: int
    fingerprint: str
    media_id: str
    title_hash: str
    evidence: str
    created: float
    title: str
    payload_hash: str


def target(store, operation):
    # Check both journal copies before the normal receipt overlay can hide a conflict.
    record = store._read(operation)
    payload = verified_payload(record)
    receipt = read_json(store._path(operation, "receipt.json")).get("receipt")
    fingerprint = payload.get("wechatAccountFingerprint")
    if (record["state"] not in ("success", "remote_succeeded", "submitting", "unknown")
            or record["platform"] != "wechat-oa" or payload.get("draft") is not True
            or not payload.get("accountId") or not payload.get("bindingGeneration")
            or not isinstance(fingerprint, str) or not re.fullmatch("[a-f0-9]{64}", fingerprint)
            or not isinstance(receipt, dict) or receipt.get("draft") is not True
            or receipt.get("success") is not True or receipt.get("accountFingerprint") != fingerprint
            or not isinstance(media := receipt.get("media_id"), str) or not re.fullmatch("[1-9][0-9]{0,30}", media)
            or record.get("receipt", receipt) != receipt or receipt.get("exitCode", 0) != 0):
        raise ValueError("invalid browser draft acknowledgement")
    title = payload["title"].strip() or payload["body"].strip()[:20]
    datetime.fromtimestamp(record["created_at"], timezone.utc)
    raw = json.dumps([operation, record["payload_hash"], receipt], sort_keys=True, allow_nan=False)
    return Target(operation, payload["accountId"], payload["bindingGeneration"], fingerprint, media,
                  sha256(title[:64].encode()).hexdigest(), sha256(raw.encode()).hexdigest(),
                  record["created_at"], title[:64], record["payload_hash"])


def probe(script: Path, originals: list[Target], profile_base: Path, env: dict):
    data = {"fingerprint": originals[0].fingerprint, "profileBase": str(profile_base),
            "targets": {item.media_id: item.title_hash for item in originals}}
    try:
        proc = subprocess.run([sys.executable, str(script)], input=json.dumps(data), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=75, text=True)
        status = proc.stdout.strip()
        if proc.returncode == 0:
            if status in FAILURES:
                return status
            if len(status) < 65536:
                parsed = json.loads(status)
                if isinstance(parsed, dict) and parsed.keys() == data["targets"].keys():
                    return parsed
    except subprocess.TimeoutExpired:
        return "timeout"
    except (OSError, ValueError):
        pass
    return "runner"


def _observation(raw):
    """Whitelist browser output and stored observations. Never echo a runner diagnostic."""
    if isinstance(raw, str):
        raw = {"status": "unconfirmed", "reason": raw} if raw in FAILURES else {"status": raw}
    if not isinstance(raw, dict):
        raise ValueError
    status, reason = raw.get("status"), raw.get("reason")
    if (status not in MESSAGES or status == "unchecked"
            or (reason is not None and (reason not in FAILURES or status != "unconfirmed"))):
        raise ValueError
    result = {"status": status, "reason": reason}
    for key in ("draftPages", "publicationPages"):
        pages = raw.get(key, [])
        if (not isinstance(pages, list) or len(pages) > 5 or any(type(n) is not int for n in pages)
                or pages != list(range(1, len(pages) + 1))):
            raise ValueError
        result[key] = pages
    for key in ("titleMatched", "deleted"):
        value = raw.get(key)
        if value is not None and type(value) is not bool:
            raise ValueError
        result[key] = value
    result.update(workId=None, publishedAt=None, sentAt=None)
    if status in ("published", "deleted", "sent"):
        work = raw["workId"]
        if (not re.fullmatch("[1-9][0-9]{0,30}_1", work)
                or (status == "deleted") != (result["deleted"] is True) or not result["publicationPages"]):
            raise ValueError
        result["workId"] = work
        time_field = "sentAt" if status == "sent" else "publishedAt"
        if status == "sent" and (not raw.get(time_field) or result["deleted"] is not False):
            raise ValueError
        if raw.get(time_field):
            timestamp = datetime.fromisoformat(raw[time_field])
            if timestamp.utcoffset() is None:
                raise ValueError
            result[time_field] = timestamp.astimezone(timezone.utc).isoformat()
        link = raw.get("articleUrl")
        if (status == "published" and result["deleted"] is False and isinstance(link, str)
                and re.fullmatch(r"https://mp[.]weixin[.]qq[.]com/s/[a-zA-Z0-9_-]{12,80}", link)):
            result["articleUrl"] = link
    return result


INVALID = (HarnessError, KeyError, TypeError, AttributeError, ValueError, OSError, OverflowError)
CONFIRMED = {"published", "sent", "deleted", "present", "changed"}


def _timestamp(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("missing timezone")
    return timestamp.isoformat()


def _cached(store, original, generation):
    saved = read_json(store._path(original.operation, "wechat-readback.json"))
    if saved and type(saved["generation"]) is not int:
        raise ValueError("invalid generation")
    if not saved or saved["generation"] != generation:
        return {**_observation("unconfirmed"), "status": "unchecked", "observedAt": None}, None
    if saved["evidence"] != original.evidence:
        raise ValueError("changed acknowledgement")
    latest = {**_observation(saved), "observedAt": _timestamp(saved["observedAt"])}
    confirmed = saved.get("lastConfirmed")
    if latest["status"] in CONFIRMED:
        confirmed = latest
    elif confirmed is not None:
        confirmed = {**_observation(confirmed), "observedAt": _timestamp(confirmed["observedAt"])}
        if confirmed["status"] not in CONFIRMED:
            raise ValueError("invalid historical result")
    return latest, confirmed


def _view(original, generation, latest, confirmed):
    observation = {k: v for k, v in latest.items() if k != "articleUrl"}
    message = FAILURES.get(observation["reason"], "") + MESSAGES[observation["status"]]
    if observation["status"] in ("published", "deleted", "sent") and observation["titleMatched"] is False:
        message += "作品标题与原存稿不同，内容版本待核实。"
    previous = None
    if confirmed:
        previous = {field: confirmed[field] for field in (
            "status", "observedAt", "workId", "publishedAt", "sentAt", "titleMatched", "deleted")}
    return {"operationId": original.operation, "accountId": original.account, "bindingGeneration": generation,
            "originalGeneration": original.original_generation, "originalSuccess": True,
            "originalAt": datetime.fromtimestamp(original.created, timezone.utc).isoformat(),
            "originalTitle": original.title, "lastConfirmed": previous, **observation,
            "feedbackEligible": _eligible(latest), "publiclyAccessible": None, "message": message}


def _belongs(original, account, generation, fingerprint):
    return (original.account == account and original.fingerprint == fingerprint
            and type(generation) is int and generation >= original.original_generation)


def listing(store, account, generation, fingerprint, limit, cursor):
    candidates = []
    for path in (store.root / "operations").glob("*/operation.json"):
        try:
            original = target(store, path.parent.name)
            if _belongs(original, account, generation, fingerprint):
                candidates.append(original)
        except INVALID:
            continue
    candidates.sort(key=lambda item: (item.created, item.operation), reverse=True)
    if cursor:
        start = next((i for i, item in enumerate(candidates) if item.operation == cursor), None)
        if start is None:
            raise ValueError("invalid continuation")
        candidates = candidates[start + 1:]
    page = candidates[:limit]
    items, failed = [], []
    for original in page:
        try:
            items.append(cached(store, original, generation))
        except INVALID:
            failed.append(original.operation)
    return {"items": items, "failedOperationIds": failed,
            "nextCursor": page[-1].operation if len(candidates) > limit else None}


def cached(store, original, generation):
    latest, confirmed = _cached(store, original, generation)
    if target(store, original.operation) != original:
        raise ValueError("changed acknowledgement")
    return _view(original, generation, latest, confirmed)


def refresh(store, originals, generation, recheck, reader):
    """Acquire the requested local slots first, then share one bounded channel read."""
    items, failed = [], []
    if not 1 <= len(originals) <= 50 or len({item.media_id for item in originals}) != len(originals):
        raise ValueError("ambiguous selection")
    with ExitStack() as locks:
        for item in originals:
            lock = FileLock(store._path(item.operation, "wechat-readback.lock"))
            if not lock.acquire(blocking=False):
                raise ValueError("readback in progress")
            locks.callback(lock.close)
            if (not _belongs(item, originals[0].account, generation, originals[0].fingerprint)
                    or target(store, item.operation) != item):
                raise ValueError("scope changed")
        recheck()
        raw = reader(originals)
        recheck()
        observed = datetime.now(timezone.utc).isoformat()
        for item in originals:
            try:
                result = raw.get(item.media_id) if isinstance(raw, dict) else raw
                latest = _observation(result)
            except (KeyError, TypeError, ValueError, OverflowError):
                latest = _observation("runner")
            latest["observedAt"] = observed
            try:
                with store._lock(item.operation):
                    if target(store, item.operation) != item:
                        raise ValueError("changed acknowledgement")
                    _, confirmed = _cached(store, item, generation)
                    if latest["status"] in CONFIRMED:
                        confirmed = latest
                    recheck()
                    write_json(store._path(item.operation, "wechat-readback.json"), {
                        "generation": generation, "evidence": item.evidence, **latest,
                        "lastConfirmed": confirmed if latest["status"] not in CONFIRMED else None,
                    })
                    items.append(_view(item, generation, latest, confirmed))
            except INVALID:
                failed.append(item.operation)
    return {"items": items, "failedOperationIds": failed, "nextCursor": None}


def _eligible(latest):
    return bool(latest["status"] == "published" and latest.get("articleUrl")
                and latest.get("publishedAt") and latest["titleMatched"] is True
                and latest["deleted"] is False)


def feedback_source(store, operation, account, generation, fingerprint):
    """Caller resolves the current named grant and actor. No browser or dispatch."""
    try:
        original = target(store, operation)
        if not _belongs(original, account, generation, fingerprint):
            raise ValueError
        latest, _ = _cached(store, original, generation)
        if not _eligible(latest) or target(store, operation) != original:
            raise ValueError
        return {"operationId": operation, "accountId": account, "bindingGeneration": generation,
                "originalGeneration": original.original_generation, "originalTitle": original.title,
                "payloadSha256": original.payload_hash, **{key: latest[key] for key in (
                    "titleMatched", "articleUrl", "workId", "publishedAt", "observedAt", "deleted", "status")}}
    except INVALID:
        raise ValueError("原公众号作品缺少当代可核对的单篇发表记录") from None
