#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""读取知乎文章的根评论。默认使用本机知乎 Profile，--public 使用独立会话。"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit


PROFILE_DIR = Path.home() / ".easel-browser-profiles" / "ZhihuProfile"
ARTICLE_HOST = "zhuanlan.zhihu.com"
COMMENT_HOSTS = {ARTICLE_HOST, "www.zhihu.com"}
ACCOUNT_URL = "https://www.zhihu.com/api/v4/me"
ACCOUNT_ERROR = "无法确认已登录的知乎账号与所选账号一致。"


class CommentReadError(RuntimeError):
    """无法从文章评论接口确认读取结果。"""


def canonical_article_url(article_url: str) -> tuple[str, str]:
    if re.search(r"[\x00-\x20\x7f]", article_url):
        raise ValueError("请输入知乎文章链接 https://zhuanlan.zhihu.com/p/<数字 ID>")
    try:
        url = urlsplit(article_url)
    except ValueError:
        raise ValueError("请输入知乎文章链接 https://zhuanlan.zhihu.com/p/<数字 ID>") from None
    article = re.fullmatch(r"/p/([0-9]+)", url.path)
    if url.scheme != "https" or url.netloc != ARTICLE_HOST or article is None or "#" in article_url:
        raise ValueError("请输入知乎文章链接 https://zhuanlan.zhihu.com/p/<数字 ID>")
    return f"https://{ARTICLE_HOST}{url.path}", article.group(1)


def is_article_comment_request(request, article_id: str) -> bool:
    try:
        url = urlsplit(request.url)
    except ValueError:
        return False
    return (
        request.method == "GET"
        and url.scheme == "https"
        and url.netloc in COMMENT_HOSTS
        and url.path in {
            f"/api/v4/articles/{article_id}/comments",
            f"/api/v4/comment_v5/articles/{article_id}/root_comment",
            f"/api/v5/comment_v5/articles/{article_id}/root_comment",
        }
    )


def read_comment_response(response) -> list[dict]:
    if response.status != 200:
        raise CommentReadError(f"知乎文章评论接口返回 HTTP {response.status}。")
    try:
        body = response.json()
    except Exception:
        raise CommentReadError("知乎文章评论接口未返回可读的 JSON。") from None
    if not isinstance(body, dict) or "error" in body or not isinstance(body.get("data"), list):
        raise CommentReadError("知乎文章评论接口未返回可确认的评论列表。")

    rows = []
    for comment in body["data"]:
        if not isinstance(comment, dict) or not isinstance(comment.get("content"), str):
            raise CommentReadError("知乎文章评论接口返回了无法识别的评论。")
        author = comment.get("author") or {}
        reply_to = comment.get("reply_to_author") or {}
        if not isinstance(author, dict) or not isinstance(reply_to, dict):
            raise CommentReadError("知乎文章评论接口返回了无法识别的评论作者。")
        # v4 may wrap user information in a member object.
        author = author.get("member") or author
        reply_to = reply_to.get("member") or reply_to
        if not isinstance(author, dict) or not isinstance(reply_to, dict):
            raise CommentReadError("知乎文章评论接口返回了无法识别的评论作者。")
        rows.append({
            "id": comment.get("id"),
            "author": author.get("name", ""),
            "content": comment["content"],
            "vote_count": comment.get("vote_count", 0),
            "created_time": comment.get("created_time", 0),
            "reply_to": reply_to.get("name", ""),
        })
    return rows


def require_article_page(page, article_url: str) -> None:
    try:
        current_url, _ = canonical_article_url(page.url)
    except ValueError:
        current_url = None
    if current_url != article_url:
        raise CommentReadError("知乎未停留在指定文章页，可能需要登录或验证。")


def read_article_page(page, article_url: str, article_id: str, limit: int) -> list[dict]:
    captured = []
    seen_ids: set[str] = set()
    verified_response = False
    read_error = None

    def on_response(response):
        nonlocal verified_response, read_error
        if not is_article_comment_request(response.request, article_id):
            return
        try:
            rows = read_comment_response(response)
        except CommentReadError as error:
            read_error = error
            return

        verified_response = True
        for row in rows:
            if len(captured) >= limit:
                break
            if row["id"] is not None:
                key = str(row["id"])
                if key in seen_ids:
                    continue
                seen_ids.add(key)
            captured.append(row)

    def on_request_failed(request):
        nonlocal read_error
        if is_article_comment_request(request, article_id):
            read_error = CommentReadError("知乎文章评论接口请求失败。")

    page.on("response", on_response)
    page.on("requestfailed", on_request_failed)
    navigation = page.goto(article_url, timeout=40000, wait_until="domcontentloaded")
    if navigation is None or navigation.status != 200:
        status = navigation.status if navigation is not None else "未知"
        raise CommentReadError(f"知乎文章页读取失败（HTTP {status}）。")
    require_article_page(page, article_url)

    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(2000)
    require_article_page(page, article_url)

    if len(captured) < limit and read_error is None:
        # Only activate controls that explicitly open the article's comments.
        comments = page.get_by_role("button", name=re.compile(r"^(?:查看全部评论|[0-9]+\s*条评论)$"))
        if comments.count() == 1 and comments.is_visible():
            comments.click(timeout=3000)
        page.wait_for_timeout(3000)
        require_article_page(page, article_url)

    if read_error is not None:
        raise read_error
    if not verified_response:
        raise CommentReadError("未收到可确认的文章评论接口响应，可能需要登录或验证。")
    return captured


def fetch_comments(article_url: str, limit: int = 100, *, public: bool = False) -> list[dict]:
    """通过文章页读取已确认属于该文章的根评论。"""
    return _fetch_comments(article_url, limit, None if public else PROFILE_DIR)


def fetch_bound_comments(
    article_url: str, expected_subject: str, profile_dir: str | Path, limit: int = 100,
) -> list[dict]:
    """核验指定浏览器会话的身份后读取文章根评论。"""
    if not isinstance(expected_subject, str) or not expected_subject.strip() or not profile_dir:
        raise CommentReadError(ACCOUNT_ERROR)
    return _fetch_comments(article_url, limit, profile_dir, expected_subject)


def _require_bound_account(context, expected_subject: str) -> None:
    from playwright.sync_api import Error

    try:
        response = context.request.get(ACCOUNT_URL, timeout=3000, max_redirects=0)
        if response.status != 200 or response.url != ACCOUNT_URL:
            raise CommentReadError(ACCOUNT_ERROR)
        account = response.json()
    except (Error, ValueError):
        raise CommentReadError(ACCOUNT_ERROR) from None
    if not isinstance(account, dict) or "error" in account or account.get("id") != expected_subject:
        raise CommentReadError(ACCOUNT_ERROR)


def _fetch_comments(
    article_url: str, limit: int, profile_dir: str | Path | None, expected_subject: str | None = None,
) -> list[dict]:
    article_url, article_id = canonical_article_url(article_url)
    if limit < 0:
        raise ValueError("评论条数上限不能为负数")
    if limit == 0 and expected_subject is None:
        return []

    from playwright.sync_api import Error, sync_playwright

    try:
        with sync_playwright() as playwright:
            if profile_dir is None:
                browser = playwright.chromium.launch(
                    channel="chrome", headless=True, chromium_sandbox=True,
                )
                try:
                    page = browser.new_page()
                    return read_article_page(page, article_url, article_id, limit)
                finally:
                    browser.close()

            context = playwright.chromium.launch_persistent_context(
                str(profile_dir), headless=True, chromium_sandbox=True,
            )
            try:
                if expected_subject is not None:
                    _require_bound_account(context, expected_subject)
                if limit == 0:
                    return []
                page = context.new_page()
                return read_article_page(page, article_url, article_id, limit)
            finally:
                context.close()
    except Error:
        raise CommentReadError("浏览器未能完成知乎文章评论读取。") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("article_url", help="知乎文章完整 URL，如 https://zhuanlan.zhihu.com/p/<id>")
    parser.add_argument("--limit", type=int, default=100, help="最多返回的评论条数（0 表示不抓取）")
    parser.add_argument("--public", action="store_true", help="用独立的 Chrome 会话读取公开评论")
    args = parser.parse_args()
    if not args.public and args.limit > 0 and os.environ.get("EASEL_ROOT"):
        parser.exit(1, "经营实例请从当前账号的知乎文章评论入口读取，公开读取可使用 --public。\n")
    try:
        comments = fetch_comments(args.article_url, args.limit, public=args.public)
    except ValueError as error:
        parser.error(str(error))
    except (CommentReadError, ImportError) as error:
        message = str(error) if isinstance(error, CommentReadError) else "需要安装 Playwright 才能读取评论。"
        parser.exit(1, f"{message}\n")
    print(json.dumps(comments, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
