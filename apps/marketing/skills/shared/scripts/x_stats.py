#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""x_stats.py — 推特 X 创作数据采集（浏览器 DOM，无需付费 API）。

为什么不走官方 API：X 自 2026 年起取消免费层（按量付费），且自助层移除了
followers_count；headless 下 GraphQL 响应也被保护（字段返回 null）。
实测可行路径是**读个人主页 DOM**（2026-10 验证拿到粉丝/关注/帖子数）。

数据来源：
    1. 从账户切换按钮或本人资料入口读 handle，具名采集再次核对登录主体
    2. /<handle> 主页读统计行：「N 正在关注」「N 关注者」「N 帖子」

输出格式与 account_stats.py 对齐，供 /api/analytics 消费。

用法：
    x_stats.py fetch [--handle HANDLE]
    x_stats.py fetch --own-account-subject HANDLE
    x_stats.py selftest
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BROWSER_PROFILES = Path.home() / ".easel-browser-profiles"
PROFILE = "TwitterXProfile"

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _launch_kwargs() -> dict:
    """复用 web_publisher 的代理/UA 策略（X 需外网代理 + headless UA 伪装）。"""
    try:
        import web_publisher as wp
        cfg = wp.PLATFORMS.get("twitter-x") or {}
        return wp._launch_kwargs(cfg, "twitter-x", headless=True)
    except Exception:
        return {"args": ["--no-sandbox", "--disable-gpu"]}


def _parse_count(text: str) -> int | None:
    """「1,234」「1.2万」「11」→ int。"""
    if not text:
        return None
    t = text.replace(",", "").replace("，", "").strip()
    m = re.search(r"([\d.]+)\s*(万|w|k|m|b|亿)?", t, re.I)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    if unit in ("万", "w"):
        n *= 10_000
    elif unit in ("k",):
        n *= 1_000
    elif unit == "亿":
        n *= 100_000_000
    elif unit == "m":
        n *= 1_000_000
    elif unit == "b":
        n *= 1_000_000_000
    return int(round(n))


TWEETS_JS = r"""() => {
  const arts = [...document.querySelectorAll('article[data-testid="tweet"]')];
  const num = (s) => {
    if (!s) return null;
    const m = String(s).replace(/,/g, '').match(/([\d.]+)\s*(万|w|k|m|b|亿)?/i);
    if (!m) return null;
    let n = parseFloat(m[1]);
    const u = (m[2] || '').toLowerCase();
    if (u === '万' || u === 'w') n *= 10000;
    else if (u === 'k') n *= 1000;
    else if (u === '亿') n *= 100000000;
    else if (u === 'm') n *= 1000000;
    else if (u === 'b') n *= 1000000000;
    return Math.round(n);
  };
  const ariaNum = (a, tid) => {
    const el = a.querySelector('[data-testid="' + tid + '"]');
    if (!el) return null;
    const r = num(el.getAttribute('aria-label') || '');
    if (r !== null) return r;
    const sp = el.querySelector('span[data-testid="' + tid + '"]');
    return sp ? num(sp.innerText) : null;
  };
  return arts.map(a => {
    const txtEl = a.querySelector('[data-testid="tweetText"]');
    const text = txtEl ? txtEl.innerText : '';
    const linkEl = a.querySelector('a[href*="/status/"]');
    const link = linkEl ? linkEl.getAttribute('href') : '';
    const viewEl = a.querySelector('[aria-label*="查看"], [aria-label*="View"]');
    return {
      text: text.replace(/\n+/g, ' ').slice(0, 80),
      url: link ? ('https://x.com' + (link.startsWith('/') ? link : '/' + link)) : '',
      replies: ariaNum(a, 'reply'),
      retweets: ariaNum(a, 'retweet'),
      likes: ariaNum(a, 'like'),
      views: viewEl ? num(viewEl.getAttribute('aria-label')) : null
    };
  }).filter(t => t.text || t.url);
}"""

IDENTITY_JS = r"""() => {
  const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
  const selectors = [...document.querySelectorAll('[data-testid="SideNav_AccountSwitcher_Button"]')].filter(visible);
  const links = [...document.querySelectorAll('a[data-testid="AppTabBar_Profile_Link"]')].filter(visible);
  return {handles: selectors.flatMap(e => e.innerText.split(/\s+/).filter(t => /^@[a-zA-Z0-9_]{1,15}$/.test(t))),
          links: links.map(e => e.href)};
}"""

PROFILE_JS = r"""() => {
  const main = document.querySelector('[data-testid="primaryColumn"]') || document;
  const links = [...main.querySelectorAll(
    'a[href*="/following"], a[href*="/followers"], a[href*="/verified_followers"]')]
    .filter(a => !a.closest('article, aside, [data-testid="UserCell"]') && a.getClientRects().length);
  const stats = links.map(a => ({href: a.href, text: (a.innerText || '').replace(/\n/g, ' ').trim()}));
  const title = document.title || '';
  const handleMatch = title.match(/\(@([A-Za-z0-9_]+)\)/);
  const profile = main.querySelector('[data-testid="UserName"]');
  const names = (profile?.innerText || '').split(/\s+/).filter(t => /^@[a-zA-Z0-9_]{1,15}$/.test(t));
  const header = main.querySelector('h2[role="heading"], h2');
  const region = header?.parentElement?.parentElement;
  const heading = region && !region.closest('article, aside') && !region.querySelector('article, aside')
    ? region.innerText.split('\n') : [];
  const totals = heading.filter(text => /^[\d,]+\s*(帖子|Posts)$/i.test(text.trim()));
  const line = totals.length === 1 ? totals[0] : '';
  const body = document.body.innerText || '';
  const postMatch = body.match(/([\d,]+)\s*(帖子|Posts)/i);
  return {stats, title, handle: handleMatch ? handleMatch[1] : '', names,
          headerPosts: line || '', posts: postMatch ? postMatch[1] : '', name: title.split('(')[0].trim()};
}"""


def _handle(value):
    if not isinstance(value, str) or not re.fullmatch(r"@?[A-Za-z0-9_]{1,15}", value):
        raise ValueError("无法核实 X 用户名")
    return value.removeprefix("@").lower()


def _path(value):
    if not isinstance(value, str) or not value or any(c.isspace() for c in value) or value.startswith("//"):
        raise ValueError("X 资料链接无效")
    url = urlsplit(value)
    if not value.startswith("/") and (url.scheme != "https" or url.netloc.lower() != "x.com"):
        raise ValueError("X 资料链接域名不一致")
    return url.path.removesuffix("/")


def _login_owner(page):
    info = page.evaluate(IDENTITY_JS)
    handles = {_handle(item) for item in info["handles"]}
    for link in info["links"]:
        handles.add(_profile_owner(link))
    if len(handles) != 1:
        raise ValueError("无法核实当前 X 登录账号，请检查本号登录状态")
    return handles.pop()


def _profile_owner(url):
    match = re.fullmatch(r"/([a-zA-Z0-9_]{1,15})", _path(url))
    if not match:
        raise ValueError("X 个人主页地址无效")
    return _handle(match[1])


def _profile_counts(handle, stats):
    if not isinstance(stats, list):
        raise ValueError("X 资料统计格式无效")
    values = {"followers": None, "following": None}
    for stat in stats:
        if not isinstance(stat, dict):
            raise ValueError("X 资料统计格式无效")
        match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/(following|followers|verified_followers)", _path(stat.get("href")))
        if not match or _handle(match[1]) != handle:
            raise ValueError("X 资料统计与当前主体不一致")
        key = "following" if match[2] == "following" else "followers"
        label = r"(?:Following|正在关注|关注中)" if key == "following" else r"(?:Followers?|关注者|粉丝)"
        text = stat.get("text")
        if not isinstance(text, str) or not re.fullmatch(
                r"(?:\d+|\d{1,3}(?:[,，]\d{3})+)(?:\.\d+)?\s*[万亿wkmb]?\s*" + label, text.strip(), re.I):
            continue
        number = _parse_count(text)
        if number is None:
            continue
        if values[key] not in (None, number):
            raise ValueError("X 同一统计项目出现多个数值，请重新核对")
        values[key] = number
    return values


def verified_account_counts(result, expected):
    """Recheck the named runner response before associating it with the binding."""
    expected = _handle(expected)
    proof = result.get("identityEvidence")
    if result.get("loggedIn") is not True or result.get("platform") != "twitter-x" or not isinstance(proof, dict):
        raise ValueError("缺少 X 本号读取凭据")
    for candidate in (proof.get("homeHandle"), proof.get("loginHandle"), result.get("handle")):
        if _handle(candidate) != expected:
            raise ValueError("X 登录主体与绑定不一致")
    url = proof.get("profileUrl")
    if not isinstance(url, str) or not url.startswith("https://") or _profile_owner(url) != expected:
        raise ValueError("X 最终主页与绑定不一致")
    counts = _profile_counts(expected, proof.get("stats"))
    posts = proof.get("headerPosts")
    if not isinstance(posts, str) or posts and not re.fullmatch(
            r"(?:\d+|\d{1,3}(?:,\d{3})+)\s*(?:帖子|Posts)", posts.strip(), re.I):
        raise ValueError("X 作品数缺少主页依据")
    counts["posts"] = _parse_count(posts)
    for key in ("followers", "posts"):
        if counts[key] != result.get(key):
            raise ValueError("X 统计与主页凭据不一致")
    # Likes from visible posts do not establish the account total.
    return {"followers": result.get("followers"), "posts": result.get("posts"), "likes": None}


def _visible_total(tweets, metric):
    values = [tweet.get(metric) for tweet in tweets]
    return sum(values) if values and None not in values else None


def _display_metric(value):
    return "未读到" if value is None else str(value)


def fetch(handle: str = "", *, own_account_subject: str = "") -> dict:
    from playwright.sync_api import sync_playwright
    import web_publisher as wp
    if handle and not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle):
        raise ValueError("X handle must contain 1–15 letters, digits or underscores")

    profile = BROWSER_PROFILES / PROFILE
    result = {"platform": "twitter-x", "name": "推特 X", "nickname": "",
              "loggedIn": False, "followers": None, "likes": None,
              "following": None, "posts": None, "metrics": [], "notes": [],
              "overview": [], "growth": {}, "fetched_at": int(time.time()),
              "warning": ""}
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=True, locale="zh-CN", **_launch_kwargs())
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=60000)
            wp._settle_login(page, wp.PLATFORMS["twitter-x"])
            if not wp._is_logged_in(page, wp.PLATFORMS["twitter-x"]):
                result["warning"] = "X 登录态未核实，请在账号页重新登录"
                return result
            # The legacy explicit --handle can read a public profile. A named collection
            # must establish the authenticated owner independently of the requested target.
            own = _handle(own_account_subject) if own_account_subject else None
            home = _login_owner(page) if own or not handle else None
            if own and (home != own or _path(page.url) != "/home"):
                raise ValueError("X 登录主体与绑定不一致，请切换账号后重试")
            handle = _handle(handle or home)
            if own and handle != own:
                raise ValueError("指定主页与当前账号不一致")
            page.goto(f"https://x.com/{handle}", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(8000)
            for _ in range(10):
                if not wp._is_logged_in(page, wp.PLATFORMS["twitter-x"]) or _profile_owner(page.url) != handle:
                    raise ValueError("未到达指定 X 主页，请重新验证登录状态")
                info = page.evaluate(PROFILE_JS) or {}
                if not info.get("handle"):
                    page.wait_for_timeout(2000)
                    continue
                observed = _handle(info["handle"])
                if observed != handle or any(_handle(n) != handle for n in info.get("names", [])):
                    raise ValueError("X 主页用户名与指定账号不一致")
                counts = _profile_counts(observed, info.get("stats"))
                posts_text = info.get("headerPosts", "") if own else info.get("posts", "")
                posts = _parse_count(posts_text)
                if counts["followers"] is not None and posts is not None:
                    break
                page.wait_for_timeout(2000)
            if not info.get("handle"):
                raise ValueError("未能核实 X 主页用户名")
            followers, following = counts["followers"], counts["following"]
            snapshot = {"platform": "twitter-x", "loggedIn": True, "handle": observed,
                        "nickname": info.get("name") or handle, "followers": followers,
                        "following": following, "posts": posts}
            if own:
                snapshot["identityEvidence"] = {
                    "homeHandle": home, "loginHandle": _login_owner(page),
                    "profileUrl": page.url, "stats": info["stats"], "headerPosts": posts_text,
                }
                verified_account_counts(snapshot, own)
            result.update(snapshot)
            result["metrics"] = [
                {"label": "关注者", "value": followers},
                {"label": "正在关注", "value": following},
                {"label": "帖子数", "value": posts},
            ]
            result["overview"] = [
                {"key": "followers", "label": "关注者", "value": followers},
                {"key": "following", "label": "正在关注", "value": following},
            ]
            if own:
                result["metricSources"] = {k: "account" for k in ("followers", "posts") if result[k] is not None}
                return result
            # 3) 推文级互动（滚动加载更多，最多 3 屏）
            tweets = []
            try:
                for _ in range(3):
                    page.mouse.wheel(0, 2000)
                    page.wait_for_timeout(2500)
                raw = page.evaluate(TWEETS_JS) or []
                seen = set()
                for t in raw:
                    key = t.get("url") or t.get("text")
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    tweets.append(t)
            except Exception:
                pass

            # 4) 推文聚合（账号级获赞用推文 likes 求和兜底）
            likes_total = _visible_total(tweets, "likes")
            views_total = _visible_total(tweets, "views")
            if likes_total is not None and result["likes"] is None:
                result["likes"] = likes_total
                result["metricSources"] = {"likes": "sample"}
            if tweets:
                result["metrics"].extend([
                    {"label": "近期推文数", "value": len(tweets)},
                    {"label": "推文总获赞", "value": likes_total},
                    {"label": "推文总查看", "value": views_total},
                ])
            result["tweets"] = tweets
            result["notes"] = [
                {"title": t["text"] or "(无文本)",
                 "url": t["url"],
                 "stat": f"赞 {_display_metric(t.get('likes'))} · 转 {_display_metric(t.get('retweets'))} · 评 {_display_metric(t.get('replies'))}"
                         + f" · 看 {_display_metric(t.get('views'))}",
                 "cover": ""}
                for t in tweets[:6]
            ]
            result["metrics_title"] = "账号快照（X 网页；官方 API 免费层已取消）"
            return result
        except Exception:  # noqa: BLE001
            result["warning"] = "无法核实 X 登录主体或主页统计，请在账号页重新验证后重试"
            return result
        finally:
            ctx.close()


def cmd_fetch(a) -> int:
    try:
        subject = getattr(a, "own_account_subject", None)
        print(json.dumps(fetch(a.handle or "", own_account_subject=_handle(subject) if subject is not None else ""),
                         ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"platform": "twitter-x", "name": "推特 X", "loggedIn": False,
                          "error": str(e)[:200], "followers": None, "likes": None,
                          "posts": None, "metrics": [], "notes": [],
                          "overview": [], "growth": {}}, ensure_ascii=False))
        return 1


def cmd_selftest(_a) -> int:
    print("x_stats 自检（离线）...", file=sys.stderr)
    assert _parse_count("11 关注者") == 11
    assert _parse_count("1,234 正在关注") == 1234
    assert _parse_count("1.2万") == 12000
    assert _parse_count("3.4k") == 3400
    assert _parse_count("") is None
    assert _parse_count("37 帖子") == 37
    print("✅ x_stats 自检通过")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="推特 X 创作数据采集（DOM）")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("fetch", help="采集并输出 JSON")
    target = p.add_mutually_exclusive_group()
    target.add_argument("--handle", help="公开主页用户名（不带 @）")
    target.add_argument("--own-account-subject", help="仅读取与指定 X 登录主体一致的本人主页")
    p.set_defaults(func=cmd_fetch)
    sub.add_parser("selftest", help="离线自检").set_defaults(func=cmd_selftest)
    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
