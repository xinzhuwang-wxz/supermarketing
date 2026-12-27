"""Associate an authenticated historical MP publication, without contacting the platform."""

from datetime import datetime, timezone
import json
import re
from urllib.parse import urlsplit

from fastapi import HTTPException

from . import wechat_browser_readback
from .dispatch_authority import has_table
from .feedback_observations import checksum


def canonical_link(link):
    try:
        parsed = urlsplit(link)
        if (parsed.scheme == "https" and parsed.hostname == "mp.weixin.qq.com" and
                not parsed.username and not parsed.password and parsed.port in (None, 443)
                and re.fullmatch(r"/s/[A-Za-z0-9_-]{12,80}/?", parsed.path)):
            return "https://mp.weixin.qq.com" + parsed.path.rstrip("/")
    except (ValueError, TypeError):
        pass
    return link


def source(store, directory, account, operation, authorize):
    generation = directory.get(account)["bindingGeneration"]
    fingerprint = authorize(account, generation)
    try:
        item = wechat_browser_readback.feedback_source(store, operation, account, generation, fingerprint)
        published = datetime.fromisoformat(item["publishedAt"])
        observed = datetime.fromisoformat(item["observedAt"])
        title = item["originalTitle"]
        if (item["operationId"] != operation or item["accountId"] != account
                or item["bindingGeneration"] != generation or not 0 < item["originalGeneration"] <= generation
                or item["status"] != "published" or item["deleted"] is not False or item["titleMatched"] is not True
                or not isinstance(title, str) or not title.strip()
                or not re.fullmatch(r"[1-9][0-9]{0,30}_1", item["workId"])
                or not re.fullmatch(r"https://mp[.]weixin[.]qq[.]com/s/[A-Za-z0-9_-]{12,80}", item["articleUrl"])
                or not re.fullmatch("[0-9a-f]{64}", item["payloadSha256"])
                or not published <= observed <= datetime.now(timezone.utc)):
            raise ValueError
    except wechat_browser_readback.INVALID:
        raise HTTPException(409, "请核实本号原操作。仅可关联标题一致、未删除且有链接和发表时间的单篇发表记录。") from None
    if authorize(account, generation) != fingerprint:
        raise HTTPException(409, "公众号主体已变化，请重新核实")
    result = dict(
        platform="wechat-oa", operationId=operation, accountId=account, bindingGeneration=generation,
        originalGeneration=item["originalGeneration"], platformWorkId=item["workId"], workLink=item["articleUrl"],
        platformVerification="verified", payloadSha256=item["payloadSha256"], deliveredTitle=title, actualTitle=title,
        publishedAt=published.astimezone(timezone.utc).isoformat(), observedAt=observed.astimezone(timezone.utc).isoformat(),
        publiclyAccessible=None, readbackSha256=checksum(item), evidence="公众号后台单篇发表记录，原稿标题一致",
    )
    # A repeated GET may have a new check timestamp. Keep the first verified inbox envelope.
    with directory.db() as db:
        if has_table(db, "feedback_inbox"):
            prior = db.execute(
                "SELECT body,digest FROM feedback_inbox WHERE account=? AND generation=? "
                "AND producer='publication-receipt' AND event=?", (account, generation, operation),
            ).fetchone()
            if prior:
                body = json.loads(prior["body"])
                saved = body["payload"]
                if checksum(body) != prior["digest"] or any(
                    saved.get(k) != value for k, value in result.items() if k not in ("observedAt", "readbackSha256")
                ):
                    raise HTTPException(409, "原作品与本次核实不一致，请核对首次关联凭据")
                return saved
    return result
