"""Browse platform pages and observe the responses they load normally."""

import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

from .types import CollectionUnavailable, PLATFORMS

DOUYIN_POSTS = "/aweme/v1/web/aweme/post/"
DOUYIN_COMMENTS = "/aweme/v1/web/comment/list/"
XHS_POSTS = "/api/sns/web/v1/user_posted"
XHS_COMMENTS = "/api/sns/web/v2/comment/page"


async def navigate(page, url, endpoint=None, identity=None):
    from playwright.async_api import Error, TimeoutError as BrowserTimeout

    responses = []
    xhs = urlsplit(url).hostname == "www.xiaohongshu.com"
    api_hosts = (
        {"edith.xiaohongshu.com", "www.xiaohongshu.com"}
        if xhs
        else {"www.douyin.com", "www-hj.douyin.com"}
    )

    def matches(response):
        parsed = urlsplit(response.url)
        return (
            endpoint is not None
            and parsed.scheme == "https"
            and parsed.netloc in api_hosts
            and parsed.path == endpoint
            and parse_qs(parsed.query).get(identity[0]) == [identity[1]]
            and response.ok
        )

    def collect(response):
        if matches(response):
            responses.append(response)

    page.on("response", collect)
    loaded = await page.goto(url, wait_until="domcontentloaded", timeout=12000)
    if not loaded or loaded.status in (401, 403, 429):
        raise CollectionUnavailable("blocked", "网页要求登录或限制访问")
    if not loaded.ok:
        raise CollectionUnavailable(
            "failure", f"公开网页请求失败（HTTP {loaded.status}）"
        )
    if endpoint and urlsplit(page.url).path == urlsplit(url).path:
        try:
            await page.wait_for_function(
                """(comments) => comments
                ? document.querySelector('[data-e2e="comment-item"], .comment-item')
                : document.querySelector('[data-e2e="user-post-list"], .note-item')
                  || document.body?.innerText.includes('服务异常，重新刷新拉取数据')""",
                arg=endpoint in (XHS_COMMENTS, DOUYIN_COMMENTS),
                timeout=6000,
            )
        except BrowserTimeout:
            pass
    target, current = urlsplit(url), urlsplit(page.url)
    same_douyin_work = (
        not xhs
        and identity
        and endpoint == DOUYIN_COMMENTS
        and current.scheme == target.scheme
        and current.netloc == target.netloc
        and current.path.rstrip("/")
        in (f"/video/{identity[1]}", f"/note/{identity[1]}")
    )
    if not same_douyin_work and (
        current.scheme,
        current.netloc,
        current.path.rstrip("/"),
    ) != (
        target.scheme,
        target.netloc,
        target.path.rstrip("/"),
    ):
        if current.path in ("/404", "/website-login/error"):
            raise CollectionUnavailable("blocked", "网页跳转到不可浏览提示")
        raise CollectionUnavailable("blocked", "公开网页跳转到登录、验证或其他页面")
    text = await page.locator("body").inner_text(timeout=3000)
    discovery_failed = (
        endpoint in (DOUYIN_POSTS, XHS_POSTS) and "服务异常，重新刷新拉取数据" in text
    )
    if endpoint and not responses and not discovery_failed:
        try:
            await page.wait_for_event("response", predicate=matches, timeout=4200)
        except BrowserTimeout:
            pass

    async def decode(response):
        try:
            declared = await response.header_value("content-length")
            if declared is not None and int(declared) > 4 * 1024 * 1024:
                return None
            raw = await response.body()
            payload = json.loads(raw) if len(raw) <= 4 * 1024 * 1024 else None
        except (ValueError, OSError, Error):
            return None
        if not isinstance(payload, dict):
            return None
        if xhs and payload.get("code") == 0 and isinstance(payload.get("data"), dict):
            return payload["data"]
        if not xhs and payload.get("status_code") == 0:
            return payload
        return None

    cursor = None
    payload = None
    offset = 0
    records = []
    list_name, selector = {
        XHS_COMMENTS: ("comments", ".comment-item"),
        DOUYIN_COMMENTS: ("comments", '[data-e2e="comment-item"]'),
        XHS_POSTS: ("notes", ".note-item"),
        DOUYIN_POSTS: ("aweme_list", '[data-e2e="user-post-list"] a[href]'),
    }.get(endpoint, (None, None))
    page_limit = 6 if endpoint == DOUYIN_POSTS else 3
    for step in range(page_limit):
        available = len(responses)
        for response in responses[offset:available]:
            batch = await decode(response)
            if batch is None:
                continue
            if not isinstance(batch.get(list_name), list):
                if payload is None:
                    payload = batch
                continue
            marker = urlsplit(response.url)
            page_cursor = parse_qs(marker.query).get(
                "cursor" if endpoint != DOUYIN_POSTS else "max_cursor"
            )
            if records and cursor == page_cursor:
                continue
            payload, cursor = batch, page_cursor
            records.extend(batch[list_name])
        if payload is None or not payload.get("has_more") or step == page_limit - 1:
            break
        offset = available
        if len(responses) > offset:
            continue
        if not records or not selector:
            break
        try:
            tail = page.locator(selector).last
            await tail.hover(timeout=1100)
            if len(responses) > offset:
                continue
            async with page.expect_event(
                "response",
                predicate=matches,
                timeout=2500,
            ):
                await page.mouse.wheel(0, 1000)
        except BrowserTimeout:
            if len(responses) == offset:
                break
    if payload is not None and records:
        payload = {**payload, list_name: records}
    return payload, text


@asynccontextmanager
async def platform_browser(platform, storage_state=None):
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError as error:
        raise CollectionUnavailable(
            "blocked", "请安装 SuperMarketing 的 Chromium 组件"
        ) from error
    try:
        async with asyncio.timeout(90), async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True, channel="chromium", chromium_sandbox=True
            )
            try:
                context = await browser.new_context(
                    locale="zh-CN",
                    accept_downloads=False,
                    service_workers="block",
                    storage_state=storage_state,
                )
                host = f"www.{PLATFORMS[platform][0]}"

                async def limit_navigation(route):
                    parsed = urlsplit(route.request.url)
                    if route.request.is_navigation_request() and (
                        parsed.scheme != "https" or parsed.netloc != host
                    ):
                        await route.abort()
                    else:
                        await route.continue_()

                await context.route("**/*", limit_navigation)
                yield context
            finally:
                await browser.close()
    except (Error, OSError, TimeoutError) as error:
        missing = "Executable doesn't exist" in str(error)
        message = (
            "缺少 Playwright Chromium；请从环境安装页安装浏览器"
            if missing
            else "网页未能完成加载；请稍后重试或切换来源"
        )
        raise CollectionUnavailable(
            "blocked" if missing else "failure", message
        ) from error
