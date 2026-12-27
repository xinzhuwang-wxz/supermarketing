"""Read public works and top-level comments from the ordinary Douyin website."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from .browser import DOUYIN_COMMENTS, DOUYIN_POSTS, navigate
from .records import normalize_comment, normalize_post, title
from .types import CollectionUnavailable, Comment, Post, Status, post_url, profile_url

POST_ID = re.compile(r"[0-9]{10,24}")
ACCOUNT_ID = re.compile(r"MS4w[A-Za-z0-9_-]{10,124}")


@dataclass
class Works:
    posts: list[Post]
    status: Status


@dataclass
class Comments:
    comments: list[Comment]
    status: Status
    visible: int
    work: Post | None = None


class DouyinCollector:
    def __init__(self, browser_context):
        self.context = browser_context

    async def discover_posts(self, account: str, *, since: datetime, url=None) -> Works:
        canonical = profile_url("douyin", account)
        if not ACCOUNT_ID.fullmatch(account) or url not in (
            None,
            canonical,
        ):
            raise ValueError("unexpected Douyin profile")
        page = await self.context.new_page()
        try:
            data, text = await navigate(
                page,
                canonical,
                DOUYIN_POSTS,
                ("sec_user_id", account),
            )
        finally:
            await page.close()
        if data is None or not isinstance(data.get("aweme_list"), list):
            if "登录后查看" in text or "安全验证" in text:
                raise CollectionUnavailable("blocked", "抖音账号作品要求登录或验证")
            raise CollectionUnavailable(
                "partial", "抖音主页已打开；作品区未返回可核实的账号作品"
            )

        discovery = "ready" if data.get("has_more") in (0, False) else "partial"
        posts = {}
        for record in data["aweme_list"]:
            try:
                post = normalize_post("douyin", account, record)
                if not POST_ID.fullmatch(post.id):
                    raise ValueError("unexpected Douyin post ID")
            except (ValueError, AttributeError, TypeError):
                discovery = "partial"
                continue
            if post.published is None or post.published >= since:
                posts[post.id] = post
        inventory = sorted(
            posts.values(),
            key=lambda post: post.published.timestamp()
            if post.published
            else float("-inf"),
            reverse=True,
        )
        return Works(inventory[:100], "partial" if len(inventory) > 100 else discovery)

    async def list_comments(
        self, post_id: str, *, url=None, include_work=False
    ) -> Comments:
        if not POST_ID.fullmatch(post_id):
            raise ValueError("unexpected Douyin post ID")
        allowed = (post_url("douyin", post_id), post_url("douyin", post_id, photo=True))
        if url is None:
            url = allowed[0]
        elif url not in allowed:
            raise ValueError("unexpected post URL")
        page = await self.context.new_page()
        detail_responses = []

        def capture_detail(res):
            route = urlsplit(res.url)
            if (
                res.ok
                and route.scheme == "https"
                and route.netloc in ("www.douyin.com", "www-hj.douyin.com")
                and route.path.rstrip("/") == "/aweme/v1/web/aweme/detail"
                and parse_qs(route.query).get("aweme_id") == [post_id]
                and len(detail_responses) < 3
            ):
                detail_responses.append(res)

        if include_work:
            page.on("response", capture_detail)
        try:
            data, text = await navigate(
                page, url, DOUYIN_COMMENTS, ("aweme_id", post_id)
            )
            visible = await page.locator('[data-e2e="comment-item"]:visible').count()
            work = (
                await self.work_metadata(page, post_id, detail_responses)
                if include_work
                else None
            )
        finally:
            await page.close()
        if data is None:
            return Comments(
                [], "blocked" if "登录后查看评论" in text else "partial", visible, work
            )
        records = data.get("comments")
        complete = data.get("has_more") in (0, False)
        if not records and (visible > 0 or data.get("total") not in (0, None)):
            return Comments([], "partial", visible, work)
        if not isinstance(records, list):
            empty = records is None and data.get("total") == 0 and complete
            return Comments([], "ready" if empty else "partial", visible, work)
        status = "ready" if complete and len(records) <= 500 else "partial"
        comments = {}
        for row in records[:500]:
            try:
                comment = normalize_comment("douyin", post_id, row)
            except (ValueError, AttributeError, TypeError):
                status = "partial"
                continue
            if comment:
                comments[comment.id] = comment
        return Comments(list(comments.values()), status, visible, work)

    @staticmethod
    async def work_metadata(page, post_id, responses):
        from playwright.async_api import Error

        headings = await page.locator(
            '[data-e2e="detail-video-info"] h1'
        ).all_inner_texts()
        author_links = await page.locator(
            '[data-e2e="user-info"] a[href]'
        ).evaluate_all(
            "(links) => links.map(link => [link.href, link.innerText.trim()])"
        )
        authors = set()
        for href, name in author_links:
            route = urlsplit(href)
            ident = route.path.removeprefix("/user/").rstrip("/")
            if (
                name
                and route.scheme == "https"
                and route.netloc == "www.douyin.com"
                and route.path.startswith("/user/")
                and ACCOUNT_ID.fullmatch(ident)
            ):
                authors.add((ident, title(name.splitlines()[0], 100)))
        author_id, author = next(iter(authors)) if len(authors) == 1 else (None, None)
        photo = urlsplit(page.url).path.startswith("/note/")
        canonical = post_url("douyin", post_id, photo=photo)
        for response in responses:
            try:
                raw_size = await response.header_value("content-length")
                if raw_size and int(raw_size) > 1024 * 1024:
                    continue
                raw = await response.body()
                if len(raw) > 1024 * 1024:
                    continue
                detail = json.loads(raw).get("aweme_detail")
                if (
                    not isinstance(detail, dict)
                    or str(detail.get("aweme_id")) != post_id
                ):
                    continue
                work = normalize_post("douyin", None, detail)
                return work.model_copy(
                    update={
                        "url": canonical,
                        "author": work.author or author,
                        "author_id": work.author_id or author_id,
                    }
                )
            except (Error, ValueError, TypeError, AttributeError):
                continue
        return Post(
            id=post_id,
            url=canonical,
            title=title(
                headings[0]
                if headings
                else (await page.title()).removesuffix(" - 抖音"),
                200,
                "未提供标题",
            ),
            published=None,
            author=author,
            author_id=author_id,
            comments_status="partial",
            comments=[],
        )
