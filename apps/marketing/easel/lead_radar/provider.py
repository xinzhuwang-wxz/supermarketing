"""Opt-in JustOneAPI collection through the vendor's documented endpoints."""

import asyncio
import json
from datetime import timedelta

import httpx

from easel.collection.records import normalize_comment, normalize_post
from .source import Post, Snapshot, SnapshotUnavailable, live_identity

BASE = "https://api.justoneapi.com"
PATHS = {
    "xiaohongshu": (
        "/api/xiaohongshu/get-user-note-list/v4",
        "/api/xiaohongshu/get-note-comment/v2",
    ),
    "douyin": (
        "/api/douyin/get-user-video-list/v1",
        "/api/douyin/get-video-comment/v1",
    ),
}
MAX_REQUESTS = 24
MAX_DISCOVERY_PAGES = 5
MAX_COMMENT_PAGES = 3


def more(value):
    if type(value) not in (bool, int) or value not in (0, 1):
        raise ValueError("invalid has_more")
    return bool(value)


def rows(data, name, *, nullable=False):
    result = data[name]
    if nullable and result is None:
        return []
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise ValueError("invalid rows")
    return result


class JustOneSource:
    def __init__(self, key, *, transport=None):
        self.key = key
        self.transport = transport

    async def read(self, platform, account, now, rules, previous):
        if not self.key:
            raise SnapshotUnavailable(
                "blocked", "JustOneAPI 未配置令牌；本轮未向供应商发出请求"
            )
        live_identity(platform, account)
        transport = self.transport or httpx.AsyncHTTPTransport(trust_env=False)
        async with transport:
            collector = Collection(transport, self.key, platform, now, rules)
            return await collector.scan(account, previous)


class Collection:
    def __init__(self, transport, key, platform, now, rules):
        self.transport, self.key, self.platform = transport, key, platform
        self.xhs = platform == "xiaohongshu"
        self.now = now
        self.post_cutoff = now - timedelta(days=rules.post_days)
        self.comment_cutoff = now - timedelta(days=rules.comment_days)
        self.requests = 0
        self.deadline = asyncio.get_running_loop().time() + 150

    async def get(self, kind, params):
        if self.requests >= MAX_REQUESTS:
            raise SnapshotUnavailable("partial", "达到单轮供应商请求上限")
        try:
            # The public transport API does not log credential-bearing URLs or follow redirects.
            remaining = self.deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise SnapshotUnavailable("partial", "达到供应商检查时间上限")
            self.requests += 1
            async with asyncio.timeout(min(70, remaining)):
                request = httpx.Request(
                    "GET",
                    BASE + PATHS[self.platform][kind],
                    params={**params, "token": self.key},
                )
                response = await self.transport.handle_async_request(request)
                try:
                    if response.status_code in (401, 403):
                        raise SnapshotUnavailable("blocked", "供应商鉴权失败或访问受限")
                    if response.status_code == 429:
                        raise SnapshotUnavailable("blocked", "供应商限流或额度不足")
                    if response.status_code != 200:
                        raise SnapshotUnavailable(
                            "failure", f"供应商请求失败（HTTP {response.status_code}）"
                        )
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 4 * 1024 * 1024:
                            raise ValueError("response size")
                    envelope = json.loads(raw)
                finally:
                    await response.aclose()
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError) as error:
            raise SnapshotUnavailable(
                "failure", "供应商请求超时、失败或回包不可读"
            ) from error
        if not isinstance(envelope, dict):
            raise SnapshotUnavailable("failure", "供应商回包格式异常")
        code = envelope.get("code")
        if code in (100, 101, 300, 302, 303, 600, 601, 602):
            raise SnapshotUnavailable("blocked", "供应商凭据、访问权限、频率或额度受限")
        data = envelope.get("data")
        if type(code) is not int or code != 0 or not isinstance(data, dict):
            raise SnapshotUnavailable("failure", "供应商未返回可用的平台数据")
        if not self.xhs and data.get("status_code") != 0:
            raise SnapshotUnavailable("failure", "供应商返回的平台请求未成功")
        return data

    async def discover_posts(self, account, cursor):
        params = (
            {"userId": account, **({"lastCursor": cursor} if cursor else {})}
            if self.xhs
            else {"secUid": account, "maxCursor": cursor or "0", "sortType": "LATEST"}
        )
        data = await self.get(0, params)
        records = rows(data, "notes" if self.xhs else "aweme_list")
        next_cursor = None
        if more(data["has_more"]):
            raw_cursor = (
                (records[-1].get("cursor") if records else None)
                if self.xhs
                else data.get("max_cursor")
            )
            if (
                type(raw_cursor) not in (str, int)
                or not str(raw_cursor)
                or len(str(raw_cursor)) > 1024
            ):
                raise ValueError("missing discovery cursor")
            next_cursor = str(raw_cursor)
        posts = [normalize_post(self.platform, account, row) for row in records]
        unpinned = [
            post
            for post, row in zip(posts, records, strict=True)
            if not row.get("sticky" if self.xhs else "is_top")
        ]
        if unpinned and all(
            post.published and post.published < self.post_cutoff for post in unpinned
        ):
            next_cursor = None
        return posts, next_cursor

    async def list_public_comments(self, post, cursor):
        params = (
            {
                "noteId": post,
                "sort": "latest",
                **({"lastCursor": cursor} if cursor else {}),
            }
            if self.xhs
            else {"awemeId": post, "page": cursor or 1}
        )
        data = await self.get(1, params)
        records = rows(data, "comments", nullable=not self.xhs)
        comments = [
            comment
            for row in records
            if (comment := normalize_comment(self.platform, post, row)) is not None
        ]
        next_cursor = None
        if more(data["has_more"]):
            if self.xhs:
                next_cursor = data.get("cursor")
                if not isinstance(next_cursor, str) or not 0 < len(next_cursor) <= 1024:
                    raise ValueError("missing comment cursor")
                if (
                    records
                    and all(
                        comment.published and comment.published < self.comment_cutoff
                        for comment in comments
                    )
                    and len(comments) == len(records)
                ):
                    next_cursor = None
            else:
                next_cursor = (cursor or 1) + 1
        return comments, next_cursor

    async def scan(self, account, previous):
        notes = set()
        known = {
            post.id: post
            for raw in previous.get("posts", [])
            if (post := Post.model_validate(raw)).published
            and post.published >= self.post_cutoff
        }
        posts = {}
        cursor = None
        resume = previous.get("discovery")
        visited = set()
        discovery_partial = False
        for _ in range(MAX_DISCOVERY_PAGES):
            try:
                batch, next_cursor = await self.discover_posts(account, cursor)
            except SnapshotUnavailable as error:
                if not visited:
                    raise
                notes.add(str(error))
                discovery_partial = True
                break
            except (KeyError, TypeError, AttributeError, ValueError) as error:
                if not visited:
                    raise SnapshotUnavailable(
                        "failure", "供应商作品列表或分页格式异常"
                    ) from error
                notes.add("作品列表或分页格式异常")
                discovery_partial = True
                break
            visited.add(cursor)
            for post in batch:
                if post.published is None or post.published >= self.post_cutoff:
                    posts[post.id] = post
            cursor = next_cursor
            if (
                cursor is not None
                and resume
                and resume != cursor
                and resume not in visited
            ):
                cursor = resume
            resume = None
            if cursor is None:
                break
            if cursor in visited:
                notes.add("作品分页游标重复")
                discovery_partial = True
                cursor = None
                break
        if cursor is not None:
            notes.add("作品分页待续")
            discovery_partial = True
        # Keep recent posts from earlier pages in the rotation when discovery is still paging.
        if cursor is not None or previous.get("discovery"):
            for key, post in known.items():
                posts.setdefault(key, post)
        if len(posts) > 100:
            notes.add("作品窗口超过 100 篇")
            discovery_partial = True
        inventory = list(posts.values())[:100]
        offsets = previous.get("comments", {})
        next_offsets = {
            post.id: offsets[post.id] for post in inventory if post.id in offsets
        }
        eligible = [post for post in inventory if post.published is not None]
        start = 0
        if eligible:
            ids = [post.id for post in eligible]
            if previous.get("next_post") in ids:
                start = ids.index(previous["next_post"])
        ring = eligible[start:] + eligible[:start]
        deferred = ring[0].id if ring else None
        collected = {}
        for post in ring:
            if (
                self.requests >= MAX_REQUESTS
                or asyncio.get_running_loop().time() >= self.deadline
            ):
                deferred = post.id
                notes.add("达到单轮请求或时间上限，剩余作品下轮继续")
                break
            deferred = None
            collected[post.id], continuation, note = await self.scan_comments(
                post, offsets.get(post.id)
            )
            if continuation is None:
                next_offsets.pop(post.id, None)
            else:
                next_offsets[post.id] = continuation
            if note:
                notes.add(note)
            if collected[post.id].comments_status == "blocked":
                break
        snapshot = Snapshot(
            platform=self.platform,
            account=account,
            captured=self.now,
            source="authorized_public",
            channel="justoneapi",
            discovery_status="partial" if discovery_partial else "ready",
            posts=[collected.get(post.id, post) for post in inventory],
            detail=f"供应商请求 {self.requests}/{MAX_REQUESTS} 次"
            + "".join("；" + note for note in sorted(notes)),
        )
        checkpoint = {
            "discovery": cursor,
            "next_post": deferred,
            "comments": next_offsets,
            "posts": [post.model_dump(mode="json") for post in inventory],
        }
        return snapshot, checkpoint

    async def scan_comments(self, post, resume):
        cursor = None
        visited = set()
        found = {}
        status, detail = "ready", ""
        for _ in range(MAX_COMMENT_PAGES):
            try:
                batch, next_cursor = await self.list_public_comments(post.id, cursor)
            except SnapshotUnavailable as error:
                status, detail = ("partial" if visited else error.status), str(error)
                cursor = resume or cursor
                break
            except (KeyError, TypeError, AttributeError, ValueError):
                status, detail = (
                    ("partial" if visited else "failure"),
                    "供应商评论列表或分页格式异常",
                )
                cursor = resume or cursor
                break
            visited.add(cursor)
            for comment in batch:
                if (
                    comment.published is None
                    or comment.published >= self.comment_cutoff
                ):
                    found[comment.id] = comment
            cursor = next_cursor
            if (
                cursor is not None
                and resume
                and resume != cursor
                and resume not in visited
            ):
                cursor = resume
            resume = None
            if cursor is None:
                break
            if cursor in visited:
                cursor = None
                status, detail = "partial", "评论分页游标重复"
                break
        if cursor is not None and status == "ready":
            status, detail = "partial", "评论分页待续"
        if len(found) > 500:
            status, detail = "partial", "评论页超过本轮 500 条上限"
        return (
            post.model_copy(
                update={
                    "comments_status": status,
                    "comments": list(found.values())[:500],
                }
            ),
            cursor,
            detail,
        )
