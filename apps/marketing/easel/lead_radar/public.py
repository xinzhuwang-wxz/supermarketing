"""Collect structured data delivered to the normal platform web pages."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import urlencode

from easel.collection.browser import XHS_COMMENTS, XHS_POSTS, navigate, platform_browser
from easel.collection.douyin import DouyinCollector
from easel.collection.records import (
    ident,
    normalize_comment,
    normalize_post,
    timestamp,
    title,
)
from easel.collection.types import Post
from .source import (
    Snapshot,
    SnapshotUnavailable,
    live_identity,
    profile_url,
    share_link,
)

XHS_STATE = re.compile(
    r"^\s*window\.__INITIAL_STATE__\s*=\s*(\{.*\})\s*;?\s*$", re.DOTALL
)
JSON_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*"|\bundefined\b')


async def _browser_subject(context, platform):
    """Use the active browser's own cookie jar, not a nickname or the monitored author."""
    if platform == "xiaohongshu":
        from xhs_publish import EXPLORE_URL, _web_account_html
        response = await context.request.get(EXPLORE_URL, timeout=6000, max_redirects=0)
        if response.status == 200 and response.url.rstrip("/") == EXPLORE_URL.rstrip("/"):
            return (_web_account_html(await response.text()) or {}).get("userId")
    elif platform == "douyin":
        from platform_readback import DOUYIN_PROFILE_API, is_douyin_profile_response
        response = await context.request.get(DOUYIN_PROFILE_API, timeout=6000, max_redirects=0)
        if response.status == 200 and is_douyin_profile_response(response.url):
            body = await response.json()
            if isinstance(body, dict) and type(body.get("status_code")) is int and body["status_code"] == 0:
                user = body.get("user_info") or body.get("user")
                uid = user.get("uid") if isinstance(user, dict) else None
                return str(uid) if type(uid) is int else uid
    return None


@asynccontextmanager
async def _bound_browser(binding):
    from easel.operating_accounts import verified_subject
    from playwright.async_api import Error, async_playwright

    platform = binding.platform
    profile = {"douyin": "DouyinProfile", "xiaohongshu": "XiaohongshuProfile"}[platform]
    path = binding.directory / "home" / ".easel-browser-profiles" / profile
    expected = verified_subject(platform, binding.subject)
    if not expected or not path.is_dir() or path.resolve() != path:
        raise SnapshotUnavailable("blocked", "采集账号未登录或绑定无效，请在账号页重新核验")
    try:
        async with asyncio.timeout(90), async_playwright() as pw:
            context = await pw.chromium.launch_persistent_context(
                str(path), headless=True, channel="chromium", chromium_sandbox=True,
                locale="zh-CN", accept_downloads=False, service_workers="block",
            )
            try:
                if verified_subject(platform, await _browser_subject(context, platform)) != expected:
                    raise SnapshotUnavailable("blocked", "采集登录身份与绑定不符，请在账号页重新核验")
                yield context
                if verified_subject(platform, await _browser_subject(context, platform)) != expected:
                    raise SnapshotUnavailable("blocked", "读取期间登录身份已变化，本次结果未保存")
            finally:
                await context.close()
    except (Error, OSError, TimeoutError, ValueError) as exc:
        raise SnapshotUnavailable("blocked", "无法核验采集账号，请检查本号登录状态和浏览器环境") from exc


class PublicSource:
    async def read(
        self,
        platform,
        account,
        now,
        rules,
        previous,
        *,
        storage_state=None,
        account_link=None,
        binding=None,
    ):
        live_identity(platform, account)
        browser = _bound_browser(binding) if binding else platform_browser(platform, storage_state)
        async with browser as context:
            channel = "login" if binding or storage_state else "public"
            key = channel + "_offset"
            snapshot, offset = await self.scan(
                context,
                platform,
                account,
                now,
                rules,
                previous.get(key, 0),
                account_link,
            )
            return snapshot.model_copy(update={"channel": channel}), {
                **previous,
                key: offset,
                "next_browser_batch": platform == "douyin" and offset != 0,
            }

    async def read_work(self, platform, url, post_id, now):
        if platform != "douyin":
            raise SnapshotUnavailable("blocked", "单篇监控目前支持抖音作品")
        async with platform_browser(platform) as context:
            collector = DouyinCollector(context)
            batch = await collector.list_comments(post_id, url=url, include_work=True)
            if batch.status == "partial" and not batch.comments:
                try:
                    retry = await collector.list_comments(
                        post_id, url=url, include_work=True
                    )
                except SnapshotUnavailable:
                    pass  # Keep the first public result if the page cannot be read again.
                else:
                    if (
                        retry.comments
                        or retry.status == "ready"
                        or (retry.work.author and not batch.work.author)
                    ):
                        batch = retry
            work = batch.work.model_copy(
                update={
                    "comments": batch.comments,
                    "comments_status": batch.status,
                }
            )
        return Snapshot(
            platform=platform,
            account=post_id,
            captured=now,
            source="authorized_public",
            channel="public",
            discovery_status="ready",
            posts=[work],
            detail=f"单篇作品免登检查，读到 {len(work.comments)} 条评论",
        )

    async def diagnose(self, platform, url, post_id):
        visible = 0
        async with platform_browser(platform) as context:
            if platform == "xiaohongshu":
                post = await self.xhs_post(context, url, post_id)
                comments, status = post.comments, post.comments_status
            else:
                batch = await DouyinCollector(context).list_comments(post_id, url=url)
                comments, status, visible = batch.comments, batch.status, batch.visible
            if not comments and status == "blocked":
                return {"status": status, "detail": "免登访问受限，未取得评论正文"}
            if not comments and status != "ready":
                detail = (
                    f"免登网页上可见 {visible} 条评论，暂缺可验证的结构化评论数据"
                    if visible
                    else "免登网页未返回可验证的评论数据"
                )
                return {"status": status, "detail": detail}
            return {
                "status": status,
                "detail": f"本次取得 {len(comments)} 条评论正文，"
                f"其中 {sum(comment.published is not None for comment in comments)} 条有时间，"
                f"{sum(comment.profile is not None for comment in comments)} 条有公开主页标识。"
                + ("当前仅核实网页已加载的评论。" if status == "partial" else ""),
            }

    async def scan(self, context, platform, account, now, rules, offset, account_link):
        url = account_link or profile_url(platform, account)
        if platform == "xiaohongshu":
            return await self.scan_xhs(context, url, account, now, rules, offset)
        collector = DouyinCollector(context)
        works = await collector.discover_posts(
            account, since=now - timedelta(days=rules.post_days), url=url
        )
        dated = [post for post in works.posts if post.published is not None]
        selected, next_offset = posts_to_check(len(dated), offset, limit=4)
        semaphore = asyncio.Semaphore(2)

        async def read_comments(post):
            async with semaphore:
                try:
                    async with asyncio.timeout(19):
                        batch = await collector.list_comments(post.id, url=post.url)
                        return post.model_copy(
                            update={
                                "comments": batch.comments,
                                "comments_status": batch.status,
                            }
                        )
                except SnapshotUnavailable as error:
                    return post.model_copy(update={"comments_status": error.status})
                except TimeoutError:
                    return post.model_copy(update={"comments_status": "failure"})

        inspected = await asyncio.gather(
            *(read_comments(dated[index]) for index in selected)
        )
        by_id = {post.id: post for post in inspected}
        comment_count = sum(len(post.comments) for post in inspected)
        return Snapshot(
            platform=platform,
            account=account,
            captured=now,
            source="authorized_public",
            channel="public",
            discovery_status=works.status,
            posts=[by_id.get(post.id, post) for post in works.posts],
            detail=f"发现 {len(works.posts)} 篇窗口内或日期待核的作品；尝试检查 {len(inspected)} 篇的评论，读到 {comment_count} 条",
        ), next_offset

    async def scan_xhs(self, context, url, account, now, rules, offset):
        page = await context.new_page()
        try:
            data, text = await navigate(page, url, XHS_POSTS, ("user_id", account))
            if data is None:
                state = await xhs_state(page)
                tabs = (state.get("user") or {}).get("notes")
                cards = (
                    tabs[0]
                    if isinstance(tabs, list) and tabs and isinstance(tabs[0], list)
                    else None
                )
                data = {"notes": cards, "has_more": True}
        finally:
            await page.close()
        records = data.get("notes")
        if not isinstance(records, list):
            if "扫码登录" in text or "手机号登录" in text or "登录即可查看" in text:
                raise SnapshotUnavailable("blocked", "小红书账号主页或作品区要求登录")
            raise SnapshotUnavailable(
                "partial", "小红书主页打开；当前未取得可核实的账号作品"
            )
        posts = {}
        valid = 0
        discovery = (
            "ready"
            if data.get("has_more") is False and len(records) <= 100
            else "partial"
        )
        cutoff = now - timedelta(days=rules.post_days)
        for record in records[:100]:
            try:
                card = record.get("noteCard") or record.get("note_card") or record
                post_id = ident(
                    record.get("id") or card.get("noteId") or card.get("note_id")
                )
                if not post_id or not re.fullmatch(r"[0-9a-f]{24}", post_id):
                    raise ValueError("note id")
                post = normalize_post(
                    "xiaohongshu",
                    account,
                    {
                        "id": post_id,
                        "display_title": card.get("displayTitle")
                        or card.get("display_title")
                        or card.get("title"),
                        "create_time": card.get("time")
                        or card.get("publishTime")
                        or card.get("createTime")
                        or card.get("create_time")
                        or card.get("publish_time"),
                        "user": {
                            "userid": (card.get("user") or {}).get("userId")
                            or (card.get("user") or {}).get("user_id"),
                            "nickname": (card.get("user") or {}).get("nickname"),
                        },
                    },
                )
            except (ValueError, TypeError, AttributeError):
                discovery = "partial"
                continue
            valid += 1
            if post.published and post.published < cutoff:
                continue
            href = post.url
            token = record.get("xsecToken") or record.get("xsec_token")
            if isinstance(token, str):
                source = (
                    record.get("xsec_source") or record.get("xsecSource") or "pc_user"
                )
                href = share_link(
                    href, urlencode({"xsec_token": token, "xsec_source": source})
                )
            posts[post_id] = (post, href)
        if not valid and records:
            raise SnapshotUnavailable(
                "blocked", "主页作品缺少可核实的笔记 ID 或源站访问受限"
            )
        result = []
        selected, next_offset = posts_to_check(len(posts), offset)
        for index, (post, href) in enumerate(posts.values()):
            if index not in selected:
                result.append(post)
                continue
            try:
                async with asyncio.timeout(19):
                    read = await self.xhs_post(context, href, post.id)
            except SnapshotUnavailable as error:
                result.append(
                    post.model_copy(
                        update={"comments_status": error.status, "url": href}
                    )
                )
                continue
            except TimeoutError:
                result.append(
                    post.model_copy(update={"comments_status": "failure", "url": href})
                )
                continue
            result.append(
                post.model_copy(
                    update={
                        "published": post.published or read.published,
                        "author": post.author or read.author,
                        "author_id": post.author_id or read.author_id,
                        "url": href,
                        "comments": read.comments,
                        "comments_status": read.comments_status,
                    }
                )
            )
        return Snapshot(
            platform="xiaohongshu",
            account=account,
            captured=now,
            source="authorized_public",
            channel="public",
            discovery_status=discovery,
            posts=result,
            detail=f"网页取得 {len(posts)} 篇候选笔记；每轮最多检查 2 篇的网页评论",
        ), next_offset

    async def xhs_post(self, context, url, post_id):
        page = await context.new_page()
        try:
            data, text = await navigate(page, url, XHS_COMMENTS, ("note_id", post_id))
            state = await xhs_state(page)
        finally:
            await page.close()
        entry = ((state.get("note") or {}).get("noteDetailMap") or {}).get(
            post_id
        ) or {}
        note = entry.get("note") or {}
        if note.get("noteId") not in (None, post_id):
            note = {}
        user = note.get("user")
        user = user if isinstance(user, dict) else {}
        work = Post(
            id=post_id,
            url=url,
            published=timestamp(note.get("time") or note.get("createTime")),
            title=title(note.get("title") or note.get("desc"), 200, "未提供标题"),
            author=title(user.get("nickname") or user.get("nickName"), 100) or None,
            author_id=ident(user.get("userId") or user.get("user_id")),
            comments_status="partial",
            comments=[],
        )
        if data is None:
            if "登录后查看" in text or "手机号登录" in text:
                return work.model_copy(update={"comments_status": "blocked"})
            return work
        records = data.get("comments")
        if not isinstance(records, list):
            return work
        status = (
            "ready"
            if data.get("has_more") is False and len(records) <= 500
            else "partial"
        )
        comments = []
        for row in records[:500]:
            try:
                if row.get("invalid") is True:
                    continue
                user = row.get("user_info") or {}
                comment = normalize_comment(
                    "xiaohongshu",
                    post_id,
                    {
                        "id": row.get("id"),
                        "note_id": row.get("note_id"),
                        "content": row.get("content"),
                        "time": row.get("create_time"),
                        "user": {
                            "userid": user.get("user_id"),
                            "nickname": user.get("nickname"),
                        },
                    },
                )
            except (ValueError, TypeError, AttributeError):
                status = "partial"
                continue
            if comment:
                comments.append(comment)
        return work.model_copy(update={"comments": comments, "comments_status": status})


async def xhs_state(page):
    for script in await page.locator("script:not([src])").all_text_contents():
        if len(script) > 4 * 1024 * 1024 or not (match := XHS_STATE.match(script)):
            continue
        try:
            return json.loads(
                JSON_LITERAL.sub(
                    lambda item: "null" if item[0] == "undefined" else item[0], match[1]
                )
            )
        except ValueError:
            continue
    return {}


def posts_to_check(total, offset, *, limit=2):
    if total <= limit:
        return range(total), 0
    # Recheck the newest work and resume older works from the last saved batch.
    start = offset + 1 if offset < total - 1 else 1
    stop = min(start + limit - 1, total)
    return (0, *range(start, stop)), stop - 1 if stop < total else 0
