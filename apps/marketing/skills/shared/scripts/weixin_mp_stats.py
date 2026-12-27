#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""
微信公众号「后台网页端」数据回收（mp.weixin.qq.com 管理员会话）。

用途：开发者接口 datacube 需认证+群发+接口权限，很多号取不到数；而后台网页端
（appmsgpublish 发表记录 / appmsganalysis 数据分析）只要管理员登录会话即可看到数据。
本脚本用 Playwright 扫码登录 mp 后台并持久化会话，再用会话调后台接口取数。

公众号管理员会话用于取数和获准的草稿写入。统计记录按已核实的公众号原始标识隔离。
mp 走直连（不经 JP 出口），避免异地安全校验。

子命令：login / whoami / stats / publish / selftest
输出：stats 打印与 account_stats.py/bili_login.py 一致的统一 JSON dict（stdout 末行以 { 开头）。
"""
import argparse
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from html.parser import HTMLParser
from hashlib import sha256
import json
import os
import re
import signal
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

if os.name == "nt":
    import msvcrt
else:
    import fcntl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import login_state  # noqa: E402

PROJECT_ROOT = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[3])


def _outputs_dir():
    return Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or PROJECT_ROOT / "outputs").expanduser().resolve()


LOGIN_DIR = _outputs_dir() / "_login"
PROFILE_NAME = "WeixinMpProfile"
MP_HOME = "https://mp.weixin.qq.com/"
LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
]
TOKEN_RE = re.compile(r"[?&]token=(\d+)")

EMPTY = {
    "platform": "wechat-oa", "name": "微信公众号", "nickname": "",
    "loggedIn": False, "followers": None, "likes": None, "following": None, "posts": None,
    "reads": None, "metrics": [], "notes": [], "overview": [],
    "period_metrics": {},
    "growth": {"last": None, "day": None, "week": None, "month": None, "year": None},
    "fetched_at": "",
}


def _die(msg, code=1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _profile_dir(base):
    root = Path(base).expanduser() if base else Path.home() / ".easel-browser-profiles"
    return root / PROFILE_NAME


_IMG_OK = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_API_MEDIA = re.compile(
    r"(?:https?://(?:127\.0\.0\.1|localhost)(?::\d+)?)?/api/media/",
    re.IGNORECASE,
)


def resolve_content_image(src, html_path):
    """Turn preview /api/media/ or relative src into a local file, else None."""
    src = unquote(str(src or "").strip())
    if not src:
        return None
    media = _API_MEDIA.match(src)
    if media:
        parts = Path(src[media.end():]).parts
        if not parts or any(part in {"", ".", ".."} for part in parts):
            return None
        if any(part.startswith(("_", ".")) for part in parts) or parts[0].lower() in {"analytics", "wechat"}:
            return None
        outputs = _outputs_dir()
        candidate = outputs.joinpath(*parts)
        if candidate.resolve() != candidate:
            return None
        try:
            candidate.relative_to(outputs)
        except ValueError:
            return None
        if candidate.suffix.lower() in _IMG_OK and candidate.is_file():
            return candidate
        return None
    if src.lower().startswith("http://") or src.lower().startswith("https://") or src.startswith("//"):
        return None
    img = Path(src)
    if not img.is_absolute():
        if html_path is None:
            return None
        img = Path(html_path).resolve().parent / img
    if img.resolve() != img or img.is_symlink():
        return None
    if img.is_file() and img.suffix.lower() in _IMG_OK and img.stat().st_size:
        return img
    return None


def _lock_profile(prof):
    lock_path = Path(prof) / ".easel.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            fh.close()
        except OSError:
            pass
        raise RuntimeError("公众号后台会话正被占用，请等当前登录、数据同步或另一篇草稿结束后再试。")
    return fh


def _unlock_profile(fh):
    if fh is None:
        return
    try:
        if os.name == "nt":
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def _proxy(explicit, disable):
    # mp 默认直连（domestic）；仅当显式 --proxy 才走代理
    if disable:
        return None
    if explicit:
        return explicit
    return None


class MpBrowserUnavailable(RuntimeError):
    """A failed browser launch provides no evidence of session expiry."""


def _launch(p, headed, base, proxy):
    prof = _profile_dir(base)
    prof.mkdir(parents=True, exist_ok=True)
    lock = _lock_profile(prof)
    kw = dict(headless=not headed, locale="zh-CN", args=LAUNCH_ARGS,
              viewport={"width": 1440, "height": 900})
    # mp 为国内站，直连即可。仅显式 --proxy 时才走代理；否则不传 proxy，
    # 并靠进程环境已清空 http(s)_proxy（见启动命令的 env -u）让 Chromium 直连。
    if proxy:
        kw["proxy"] = {"server": proxy}
    try:
        ctx = p.chromium.launch_persistent_context(str(prof), **kw)
    except Exception as exc:
        _unlock_profile(lock)
        # Keep Playwright's configured executable and the original user data
        # directory together. Never retry with system Chrome or a new profile.
        raise MpBrowserUnavailable("公众号浏览器不可用，请恢复当前环境的 Playwright Chromium 后重试") from exc
    original_close = ctx.close

    def close(*args, **kwargs):
        try:
            return original_close(*args, **kwargs)
        finally:
            _unlock_profile(lock)

    ctx.close = close
    return ctx


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _extract_token(url):
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or parsed.hostname != "mp.weixin.qq.com":
        return ""
    m = TOKEN_RE.search(url or "")
    return m.group(1) if m else ""


_LOGIN_COOKIES = frozenset({
    "slave_sid", "slave_user", "bizuin", "pass_ticket", "appmsg_token", "cert", "master_sid",
})


def _wait_login_persistence(ctx, token, timeout=15):
    """Wait for the authenticated session, not only a token in the address bar."""
    deadline = time.monotonic() + timeout
    owner = getattr(ctx, "context", ctx)
    while time.monotonic() < deadline:
        if token and any(cookie.get("name") in _LOGIN_COOKIES for cookie in owner.cookies()):
            return True
        if ctx.pages:
            ctx.pages[-1].wait_for_timeout(250)
    return False


def _account_identity(page):
    identity = {"name": "", "avatar": ""}
    for container in page.query_selector_all(".weui-desktop-account"):
        if not container.is_visible():
            continue
        name = container.query_selector(".weui-desktop-account__nickname, .account_nickname")
        avatar = container.query_selector(".weui-desktop-account__thumb img, img.weui-desktop-account__thumb, "
                                          ".weui-desktop-account__avatar img")
        if name and name.is_visible():
            text = (name.inner_text() or "").strip()
            if text:
                identity["name"] = text.splitlines()[0][:40]
        if avatar and avatar.is_visible():
            source = avatar.get_attribute("src") or ""
            if source.startswith("//"):
                source = "https:" + source
            try:
                parsed = urlparse(source)
                if parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username and not parsed.password:
                    identity["avatar"] = source
            except ValueError:
                pass
        if identity["name"] or identity["avatar"]:
            break
    return identity


def _capture_qr(page, qr_out, attempts=25, fallback=True):
    """等二维码 img 真正渲染(complete && naturalWidth>0)后再截图。"""
    Path(qr_out).parent.mkdir(parents=True, exist_ok=True)
    sel = "img[src*='qrcode'], img.login__type__container__scan__qrcode, .login__type__container__scan img"
    for _ in range(attempts):
        try:
            el = page.query_selector(sel)
            if el:
                box = el.bounding_box()
                loaded = False
                try:
                    loaded = page.evaluate("(e)=>e.complete && e.naturalWidth>10", el)
                except Exception:
                    loaded = bool(box and box["width"] > 80)
                if loaded and box and box["width"] > 80:
                    el.screenshot(path=str(qr_out))
                    return True
        except Exception:
            pass
        page.wait_for_timeout(1000)
    if not fallback:
        return False
    # 兜底：整页截（仍可能白，但至少给个东西）
    try:
        page.screenshot(path=str(qr_out), timeout=15000)
        return True
    except Exception:
        return False


def cmd_login(a):
    previous_handler = signal.getsignal(signal.SIGTERM)

    def stop_login(signum, frame):
        raise SystemExit(0)

    try:
        signal.signal(signal.SIGTERM, stop_login)
        return _run_login(a)
    except Exception as exc:
        unavailable = isinstance(exc, (MpBrowserUnavailable, ImportError))
        message = ("公众号浏览器不可用，请恢复当前环境的 Playwright Chromium 后重试" if unavailable
                   else "暂时无法核对公众号会话，请检查网络和会话占用后重试")
        # Keep prior evidence until an actual browser challenge or a verified
        # session replaces it. Browser exceptions can contain private URLs.
        if not a.status_file or login_state.read_status(a.status_file)["state"] != "success":
            login_state.write_status(a.status_file, "error", message)
        print(f"login failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 3 if unavailable else 1
    finally:
        signal.signal(signal.SIGTERM, previous_handler)


def _account_fingerprint(user_name):
    """Derive a non-secret key only from a stable public-account subject."""
    if not isinstance(user_name, str) or not re.fullmatch(r"gh_[0-9a-zA-Z_]{4,80}", user_name):
        return ""
    return sha256(("wechat-oa:" + user_name).encode()).hexdigest()


def _login_fingerprint(page, token):
    identity = _editor_ctx(page, token)
    return _account_fingerprint(identity.get("user_name"))


def _record_login(status, message, fingerprint):
    if not fingerprint:
        message += "，公众号身份待核对，不能提交稿件"
    login_state.write_status(status, "success", message, account_fingerprint=fingerprint or None)


def _run_login(a):
    from playwright.sync_api import sync_playwright
    status = a.status_file
    qr_out = a.qr_out or str(LOGIN_DIR / "wechat-oa-mp.png")
    if not status or login_state.read_status(status)["state"] != "success":
        login_state.write_status(status, "starting", "正在检查公众号后台会话…")
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(MP_HOME, wait_until="commit", timeout=60000)
            page.wait_for_timeout(1500)
            # 已登录（持久化会话仍有效）→ 直接成功
            token = _extract_token(page.url)
            if token and _wait_login_persistence(ctx, token):
                fingerprint = _login_fingerprint(page, token)
                ctx.close()
                ctx = None
                _record_login(status, "已登录（复用会话）", fingerprint)
                print("already logged in, token acquired")
                return 0
            if not _capture_qr(page, qr_out, fallback=False):
                raise RuntimeError("二维码截图失败")
            if a.headed:
                login_state.write_status(
                    status, "window_login",
                    "请在弹出的浏览器窗口里用管理员微信扫码，不要关掉那个窗口。也可以扫下面这张图。",
                    qr=str(qr_out))
            else:
                login_state.write_status(status, "qr_ready", "请用公众号管理员微信扫码", qr=str(qr_out))
            deadline = time.time() + a.timeout
            next_capture = time.monotonic() + 5
            while time.time() < deadline:
                page.wait_for_timeout(1000)
                for candidate in ctx.pages:
                    token = _extract_token(candidate.url)
                    if not token or not _wait_login_persistence(candidate, token):
                        continue
                    fingerprint = _login_fingerprint(candidate, token)
                    ctx.close()
                    ctx = None
                    _record_login(status, "登录成功", fingerprint)
                    # 不打印 token 值：它是 mp 后台会话令牌，stdout 会落进
                    # outputs/_login/wechat-oa-mp.log，避免敏感值明文落盘。
                    print("login success, token acquired")
                    return 0
                # 二维码可能刷新，定期重截
                try:
                    if time.monotonic() >= next_capture and not _extract_token(page.url):
                        _capture_qr(page, qr_out, attempts=1, fallback=False)
                        next_capture = time.monotonic() + 5
                except Exception:
                    pass
            login_state.write_status(status, "expired", "二维码超时未扫")
            _die("login timeout", 1)
        finally:
            if ctx is not None:
                ctx.close()


def _fetch_json(page, url):
    try:
        r = page.request.get(url, timeout=20000)
        txt = r.text()
        try:
            return json.loads(txt), txt
        except Exception:
            return None, txt
    except Exception as e:
        return None, f"__ERR__ {e}"


def _bound_account_totals(page, token, expected):
    """Read only counters pinned to the current MP session. No article-list sums or shared history."""
    current = _editor_ctx(page, token, request_only=True).get("user_name")
    result = {"loggedIn": True, "userId": current if _account_fingerprint(current) else None,
              "followers": None, "posts": None, "likes": None}
    if not result["userId"] or current != expected:
        return result
    counters = set()

    def capture(response):
        url = urlparse(response.url)
        if (url.scheme != "https" or url.netloc != "mp.weixin.qq.com" or url.path != "/cgi-bin/appmsgpublish"
                or response.status != 200 or parse_qs(url.query).get("token") != [token]):
            return
        try:
            body = _object(response.text())
            code = _object(body.get("base_resp")).get("ret")
            if type(code) is int and code == 0:
                value = _count(_object(body.get("publish_page")).get("publish_count"))
                if value is not None:
                    counters.add(value)
        except Exception:
            pass

    page.on("response", capture)
    page.goto(f"https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&begin=0&count=1&token={token}&lang=zh_CN",
              wait_until="domcontentloaded", timeout=30000)
    for _ in range(10):
        if counters:
            break
        page.wait_for_timeout(500)
    page.goto(f"https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token={token}&lang=zh_CN",
              wait_until="domcontentloaded", timeout=30000)
    if _extract_token(page.url) != token or urlparse(page.url).path != "/cgi-bin/home":
        return {**result, "userId": None}
    matches = re.findall(r"(?m)^\s*(?:累计关注|关注用户|粉丝数)\s*[:：]?\s*([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\s*$",
                         page.inner_text("body"))
    final = _editor_ctx(page, token, request_only=True).get("user_name")
    if final != current:
        return {**result, "userId": None}
    if len(set(matches)) == 1:
        result["followers"] = _count(matches[0].replace(",", ""))
    if len(counters) == 1:
        result["posts"] = counters.pop()
    return result


def cmd_stats(a):
    from playwright.sync_api import sync_playwright
    result = dict(EMPTY)
    result["fetched_at"] = _now()
    cap = {"publish": None, "tendency": None, "article_list": None, "user": None}

    def on_resp(resp):
        try:
            if "json" not in resp.headers.get("content-type", ""):
                return
            u = resp.url
            if "appmsgpublish" in u and cap["publish"] is None:
                cap["publish"] = resp.text()
            elif "get_article_stat_tendency" in u and cap["tendency"] is None:
                cap["tendency"] = resp.text()
            elif "get_article_list" in u and cap["article_list"] is None:
                cap["article_list"] = resp.text()
            elif ("usersummary" in u or "get_user_summary" in u or "usercumulate" in u
                  or "user_cumulate" in u) and cap["user"] is None:
                cap["user"] = resp.text()
        except Exception:
            pass

    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        expected = getattr(a, "own_account_subject", None)
        if expected is None:
            page.on("response", on_resp)
        try:
            page.goto(MP_HOME, wait_until="commit", timeout=60000)
            page.wait_for_timeout(1800)
            token = _extract_token(page.url)
            if not token:
                result["error"] = "未登录或会话失效，请重新 login 扫码"
                print(json.dumps(result, ensure_ascii=False))
                return 1
            if expected is not None:
                print(json.dumps(_bound_account_totals(page, token, expected), ensure_ascii=False))
                return 0
            result["loggedIn"] = True
            fingerprint = _account_fingerprint(_editor_ctx(page, token, request_only=True).get("user_name"))
            # 打开发表记录页，让 Vue 自然发出带正确参数的数据 XHR（我们拦截它，避免自己拼易变参数/fingerprint）
            page.goto(f"https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&begin=0&count={a.count}"
                      f"&token={token}&lang=zh_CN", wait_until="commit", timeout=60000)
            for _ in range(10):
                if cap["publish"]:
                    break
                page.wait_for_timeout(1000)
            # 打开数据分析页，触发阅读/分享趋势 + 单篇文章数据 + 用户数据 XHR
            try:
                page.goto(f"https://mp.weixin.qq.com/misc/appmsganalysis?action=report&type=daily_v2"
                          f"&token={token}&lang=zh_CN", wait_until="commit", timeout=60000)
                for _ in range(8):
                    if cap["tendency"] and cap["article_list"]:
                        break
                    page.wait_for_timeout(1000)
            except Exception:
                pass
            if a.dump_dir:
                Path(a.dump_dir).mkdir(parents=True, exist_ok=True)
                for k, v in cap.items():
                    if v:
                        Path(a.dump_dir, f"{k}.json").write_text(v, encoding="utf-8")
            _parse_publish(cap["publish"], result)
            _parse_analytics(cap, result)
            if result.get("followers") is None:
                _fetch_followers(page, token, result)
            _apply_nickname(page, result)
            if fingerprint:
                final = _account_fingerprint(_editor_ctx(page, token, request_only=True).get("user_name"))
                if final != fingerprint:
                    print(json.dumps({"error": "采集期间公众号身份变化，请重新核对"}, ensure_ascii=False))
                    return 1
            _attach_growth(result, fingerprint)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        finally:
            ctx.close()


def _deep_find(obj, keys, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys and isinstance(v, (str, int)):
                out.setdefault(k, v)
            _deep_find(v, keys, out)
    elif isinstance(obj, list):
        for x in obj:
            _deep_find(x, keys, out)


_BEIJING = timezone(timedelta(hours=8))
_TREND_FIELDS = ("read_uv", "share_uv", "read_pv", "share_pv")


def _count(value):
    """Absent, suppressed and malformed cells have no numeric value. Zero is data."""
    text = str(value).strip()
    if re.fullmatch(r"[0-9]{1,18}", text):
        return int(text)
    return None


def _mp_day(value):
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{8}", text):
            return datetime.strptime(text, "%Y%m%d").date()
        if re.fullmatch(r"\d{10}|\d{13}", text):
            return datetime.fromtimestamp(int(text[:10]), _BEIJING).date()
        if re.match(r"\d{4}-\d\d-\d\d", text):
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return (at.astimezone(_BEIJING) if at.tzinfo else at).date()
    except (ValueError, OSError, OverflowError):
        pass
    return None


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _rows(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, (list, tuple)) else []


def _article(info):
    url = unescape(str(info.get("link") or info.get("content_url") or info.get("url") or "")).strip()
    if not re.match(r"^https?://", url, re.I):
        url = ""
    day = next((day for k in ("publish_time", "publish_date", "send_time", "published_at")
                if (day := _mp_day(info.get(k)))), None)
    article = {
        "title": str(info.get("title") or ""), "url": url, "cover": info.get("cover") or "",
        "publishedOn": day.isoformat() if day else None,
    }
    for key, fields in (("articleId", ("article_id", "articleId", "articleid", "aid")),
                        ("messageId", ("appmsgid", "appmsg_id", "msgid", "msg_id", "mid")),
                        ("index", ("idx", "itemidx", "item_idx", "item_index", "index"))):
        for field in fields:
            value = str(info.get(field, "")).strip()
            if value not in ("None", "0") and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
                article[key] = value
                break
    return article


def _article_keys(article):
    """A message can contain multiple articles. Only a message + item pair identifies one."""
    keys = {}
    if article.get("articleId"):
        keys["article"] = article["articleId"]
        if match := re.fullmatch(r"(\d+)_(\d+)", article["articleId"]):
            keys["item"] = match.groups()
    if article.get("messageId") and article.get("index"):
        pair = (article["messageId"], article["index"])
        if keys.get("item", pair) != pair:
            return {}
        keys["item"] = pair
    if url := article.get("url"):
        try:
            parsed = urlparse(url)
        except ValueError:
            return {}
        query = parse_qs(parsed.query)
        if parsed.hostname == "mp.weixin.qq.com" and parsed.path == "/s" and query.get("mid") and query.get("idx"):
            pair = (query["mid"][0], query["idx"][0])
            if keys.get("item", pair) != pair:
                return {}
            keys["item"] = pair
            keys["link"] = (query.get("__biz", [""])[0], pair)
        elif parsed.hostname == "mp.weixin.qq.com" and parsed.path.startswith("/s/") and parsed.path[3:]:
            keys["url"] = parsed.path.rstrip("/")
        elif parsed.hostname != "mp.weixin.qq.com" and parsed.hostname and parsed.path.strip("/"):
            keys["url"] = parsed._replace(fragment="").geturl()
    return keys


def _article_stats(info, fields):
    return " · ".join(f"{label} {amount}" for key, label in fields
                      if (amount := _count(info.get(key))) is not None)


def _parse_publish(raw, result):
    """Keep publish-list counters separate from account-wide daily trends."""
    if not raw:
        result["error"] = "未捕获到发表记录数据（会话可能失效，重新 login）"
        return
    page = _object(_object(raw).get("publish_page"))
    if not page:
        result["error"] = "发表记录解析失败，请核实后台返回的发表记录"
        return
    notes = []
    for item in _rows(page.get("publish_list")):
        info = _object(item.get("publish_info"))
        articles = info.get("appmsgex") or info.get("appmsg_info") or ([info] if info.get("title") else [])
        if isinstance(articles, dict):
            articles = [articles]
        for article in _rows(articles):
            # Never inherit a whole message's read/like counters for each item.
            inherited = {k: row[k] for row in (item, info)
                         for k in ("publish_time", "publish_date", "send_time", "appmsgid", "msgid") if k in row}
            entry = _article({**inherited, **article})
            entry.update(readCount=_count(article.get("read_num")), likeCount=_count(article.get("like_num")),
                         stat=_article_stats(article, (("read_num", "累计阅读次数"), ("like_num", "累计点赞数"))))
            notes.append(entry)
    result["notes"] = notes[:20]
    result["posts"] = _count(page.get("publish_count"))
    records = [("已发表记录", result["posts"]), ("群发次数", _count(page.get("masssend_count"))),
               ("发表记录总数", _count(page.get("total_count")))]
    for key, field, label in (("reads", "readCount", "累计阅读次数"), ("likes", "likeCount", "累计点赞数")):
        values = [n[field] for n in result["notes"]]
        result[key] = sum(values) if values and None not in values else None
        if values:
            records.append((f"列表 {len(values)} 篇{label}", result[key]))
    result["publish_metrics"] = [{"label": label, "value": value, "vs": ""} for label, value in records]
    result["metrics"] = result["publish_metrics"]


def _daily_totals(lst):
    """Only all-scene rows (9999), or an entirely unsegmented response, count as account totals."""
    rows = _rows(lst)
    segmented = any("scene" in row for row in rows)
    by_day = {}
    for row in rows:
        if segmented and _count(row.get("scene")) != 9999:
            continue
        day = _mp_day(row.get("date") or row.get("ref_date"))
        if day:
            by_day.setdefault(day, []).append(row)
    daily = []
    for day, items in sorted(by_day.items()):
        total = {"date": day.isoformat()}
        for key in _TREND_FIELDS:
            # A repeated snapshot for a date is a single observation. Conflicting cells stay unknown.
            values = {_count(item.get(key)) for item in items} - {None}
            total[key] = values.pop() if len(values) == 1 else None
        daily.append(total)
    return daily


def _tendency_metrics(lst, days, *, today=None):
    today = today or datetime.now(_BEIJING).date()
    start = today - timedelta(days=days)
    chunk = [row for row in _daily_totals(lst) if start <= _mp_day(row["date"]) < today]
    metrics = []
    for key, label in (("read_uv", "阅读"), ("share_uv", "分享"), ("read_pv", "阅读"), ("share_pv", "分享")):
        values = [row[key] for row in chunk if row[key] is not None]
        if key.endswith("_pv") and not values:
            continue
        unit = "次数" if key.endswith("_pv") else ("人数" if days == 1 else "人日")
        metrics.append({
            "key": key, "label": label + unit, "value": sum(values) if len(values) == days else None,
            "observed": len(values), "subtotal": sum(values) if values else None, "vs": "",
        })
    covered = sum(any(row[key] is not None for key in _TREND_FIELDS) for row in chunk)
    metrics.append({"key": "days", "label": "有数据天数", "value": covered, "vs": ""})
    return metrics


def _merge_article_stats(rows, result):
    extras = []
    for row in _rows(rows):
        info = {**row, **_object(row.get("appmsg_info"))}
        article = _article(info)
        article["stat"] = _article_stats(info, (
            ("total_read_uv", "累计阅读人数"), ("int_page_read_uv", "图文页阅读人数"),
            ("read_num", "阅读次数"), ("share_num", "分享次数"), ("share_uv", "分享人数"),
        ))
        if article["stat"]:
            extras.append(article)
    notes = result.get("notes") or []
    if not notes:
        result["notes"] = extras[:20]
        return
    # Require unambiguous agreement in both directions. Titles are display text only.
    keys = [_article_keys(row) for row in extras]
    matches = []
    for note in notes:
        own = _article_keys(note)
        matches.append([i for i, other in enumerate(keys)
                        if own.keys() & other.keys() and all(own[k] == other[k] for k in own.keys() & other.keys())])
    used = set()
    for note, candidates in zip(notes, matches):
        if len(candidates) != 1 or sum(candidates[0] in others for others in matches) != 1:
            continue
        i = candidates[0]
        extra = extras[i]
        if note.get("publishedOn") and extra["publishedOn"] and note["publishedOn"] != extra["publishedOn"]:
            continue
        used.add(i)
        note["publishedOn"] = note.get("publishedOn") or extra["publishedOn"]
        note["stat"] = " · ".join(filter(None, (note.get("stat"), "单篇分析 " + extra["stat"])))
    result["unmatched_articles"] = [a for i, a in enumerate(extras) if i not in used][:20]


def _parse_analytics(cap, result, *, today=None):
    """The last complete calendar day in Beijing ends every window, even for stale feeds."""
    today = today or datetime.now(_BEIJING).date()
    source = _object(_object(cap.get("tendency")).get("all_article_stat_tendency"))
    daily = _daily_totals(source.get("list") or [])
    result["daily"] = [row for row in daily if today - timedelta(days=365) <= _mp_day(row["date"]) < today]
    result["periods"], result["period_metrics"] = {}, {}
    for key, days in (("day", 1), ("week", 7), ("month", 30), ("year", 365)):
        metrics = _tendency_metrics(result["daily"], days, today=today)
        result["period_metrics"][key] = metrics
        result["periods"][key] = {
            "days": days, "start": (today - timedelta(days=days)).isoformat(),
            "end": (today - timedelta(days=1)).isoformat(),
            "observed": metrics[-1]["value"], "complete": all(item["value"] is not None for item in metrics),
        }
    result["period_metrics"]["last"] = result["period_metrics"]["week"]
    result["metrics"] = result["period_metrics"]["week"]
    _merge_article_stats(_object(cap.get("article_list")).get("article_list") or [], result)
    found = {}
    _deep_find(_object(cap.get("user")), {"cumulate_user", "user_cumulate", "total_user", "cur_user"}, found)
    if found:
        result["followers"] = _count(next(iter(found.values())))
    if result.get("error") and not result.get("publish_metrics") and (
        result.get("notes") or result["periods"]["year"]["observed"]
    ):
        result["warning"] = result.pop("error") + "。仅展示本次可核实的分析数据。"


def _fetch_followers(page, token, result):
    for path in (
        f"https://mp.weixin.qq.com/misc/useranalysis?token={token}&lang=zh_CN",
        f"https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token={token}&lang=zh_CN",
    ):
        try:
            page.goto(path, wait_until="commit", timeout=30000)
            page.wait_for_timeout(1500)
            html = page.content()
            m = re.search(r"(累计关注|关注用户|粉丝数)[^\d%]{0,12}(\d[\d,]*)", html)
            if m and "%" not in html[m.end(): m.end() + 2]:
                result["followers"] = int(m.group(2).replace(",", ""))
                return
            txt = page.inner_text("body")
            for label in ("累计关注", "关注用户", "粉丝数"):
                mm = re.search(rf"{label}\s*[:：]?\s*([\d,]+)", txt)
                if mm:
                    result["followers"] = int(mm.group(1).replace(",", ""))
                    return
        except Exception:
            continue


def _apply_nickname(page, result):
    if result.get("nickname") and result["nickname"] != result.get("name"):
        return
    for sel in (".weui-desktop-account__nickname", ".account_nickname", "#nickname", ".weui-desktop-account__info"):
        try:
            el = page.query_selector(sel)
            if el:
                text = (el.inner_text() or "").strip().splitlines()[0].strip()
                if text and text not in ("微信公众号", result.get("name")):
                    result["nickname"] = text
                    return
        except Exception:
            continue
    if not result.get("nickname"):
        result["nickname"] = result.get("name") or "微信公众号"


def _attach_growth(result, fingerprint=""):
    import account_stats
    now = int(time.time())
    snap = {
        "ts": now,
        "followers": result.get("followers"),
        "likes": None,  # A moving page of articles cannot establish account growth.
        "posts": result.get("posts"),
    }
    result["growth"] = account_stats.scoped_growth("wechat-oa", snap, fingerprint if not result.get("error") else "")
    if not fingerprint:
        result["warning"] = (result.get("warning", "") + " 未确认公众号原始标识，本次不计入增长基线。").strip()
    result["overview"] = [
        {"key": "followers", "label": "粉丝", "value": result.get("followers")},
        {"key": "posts", "label": "已发表", "value": result.get("posts")},
        {"key": "likes", "label": "发表列表累计点赞", "value": result.get("likes")},
    ]
    result["fetched_at"] = now
    result["following"] = None


def _editor_ctx(page, token, *, request_only=False):
    """打开图文编辑器页，抽取上传所需的 ticket / user_name。

    ticket / user_name 就在**服务端渲染的 HTML** 里，因此优先用纯 HTTP 抓取（page.request.get），
    不经浏览器渲染——这样就不依赖编辑器 Vue 界面的 JS/CSS（res.wx.qq.com CDN）能否加载。
    实测该 CDN 偶发 TLS 握手卡死时，page.goto()+page.content() 会停在只有 <head> 的空壳、
    读不到 ticket（误报“编辑器改版 / 未取到 ticket”）；纯 HTTP 抓服务端 HTML 不受此影响。
    纯 HTTP 少数情况下没拿到时，再退回浏览器渲染兜底。"""
    edit = (f"https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1"
            f"&type=77&createType=0&token={token}&lang=zh_CN")

    def grab(key, html):
        m = re.search(rf'{key}["\']?\s*[:=]\s*["\']?([\w%.-]+)', html)
        return m.group(1) if m else ""

    # 1) 优先纯 HTTP 抓服务端 HTML（不渲染、不加载 res.wx.qq.com 资源）
    html = ""
    try:
        r = page.request.get(edit, timeout=8000 if request_only else 30000)
        if r.ok:
            html = r.text()
    except Exception:
        html = ""

    # 2) 纯 HTTP 没拿到 ticket（少见）→ 退回浏览器渲染再取一次
    if not request_only and not grab("ticket", html):
        try:
            page.goto(edit, wait_until="commit", timeout=60000)
            page.wait_for_timeout(3500)
            html = page.content()
        except Exception:
            pass

    return {"ticket": grab("ticket", html), "user_name": grab("user_name", html),
            "nick_name": grab("nick_name", html)}


def is_wechat_cdn(value):
    """Use the same approved image hosts as the scoped WeChat adapter."""
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return False
    try:
        parsed = urlparse(value)
        return (parsed.scheme == "https" and parsed.netloc.lower() in {"mmbiz.qpic.cn", "mmbiz.qlogo.cn"}
                and len(parsed.path) > 1)
    except ValueError:
        return False


_IMAGE_ATTRIBUTE = re.compile(r"""\s+([^\s=/>]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>\x60]+))?""")
_IMAGE_HINT = "正文图片不可用。请用单一 img src 指向稿件目录下的图片或已核对的微信图片链接。"


class _InlineImages(HTMLParser):
    """Locate only the src value in real image tags. Preserve all other markup."""

    def __init__(self, markup, html_path):
        super().__init__()
        self.html_path = html_path
        # HTMLParser can silently discard the tail of an unclosed image tag.
        self.unparsed = {m.start() for m in re.finditer(r"<img(?=[\s/>]|$)", markup, re.I)}
        self.offsets = [0, *(m.end() for m in re.finditer("\n", markup))]
        self.images = []
        self.feed(markup)
        self.close()
        if self.unparsed:
            raise ValueError(_IMAGE_HINT)

    def handle_starttag(self, tag, attrs):
        if tag in {"picture", "source", "base"}:
            raise ValueError(_IMAGE_HINT)
        if tag != "img":
            return
        line, column = self.getpos()
        base = self.offsets[line - 1] + column
        self.unparsed.discard(base)
        keys = [key for key, _ in attrs]
        if keys.count("src") != 1 or set(keys) & {"srcset", "data-src", "data-original", "data-srcset"}:
            raise ValueError(_IMAGE_HINT)
        raw = self.get_starttag_text()
        matches = list(_IMAGE_ATTRIBUTE.finditer(raw))
        if [match[1].lower() for match in matches] != keys:
            raise ValueError(_IMAGE_HINT)
        src = dict(attrs)["src"]
        if is_wechat_cdn(src):
            return
        path = resolve_content_image(src, self.html_path)
        if path is None:
            raise ValueError(_IMAGE_HINT)
        match = matches[keys.index("src")]
        self.images.append((base + match.start(2), base + match.end(2), path))


def replace_inline_images(markup, html_path, upload):
    """Check every reference before uploading. A None uploader performs only preflight."""
    images = _InlineImages(markup, html_path).images
    if upload is None:
        return markup
    urls = {}
    output = []
    last = 0
    for start, end, path in images:
        if path not in urls:
            url = upload(path)
            if not isinstance(url, str) or not url.startswith("https://"):
                raise ValueError("正文图片上传失败，已中止存草稿。请核对微信素材和图片格式。")
            urls[path] = escape(url, quote=True)
        output.extend((markup[last:start], '"' + urls[path] + '"'))
        last = end
    return "".join([*output, markup[last:]])


def article_with_top_cover(body, cover_url):
    return (f'<p><img src="{escape(cover_url, quote=True)}" alt="封面" '
            'style="display:block;width:100%;height:auto;margin:0 auto 22px"></p>' + body)


def cmd_publish(a):
    """Create a draft only after the operator has explicitly selected this action."""
    if not getattr(a, "confirm_draft", False):
        print(json.dumps({"success": False, "notSubmitted": True,
                          "error": "请在工作台核对账号、媒体与版本后明确确认本次存稿。"}, ensure_ascii=False))
        return 2
    from playwright.sync_api import sync_playwright
    import time as _t
    out = {"success": False, "media_id": "", "error": None}
    html = Path(a.html).read_text(encoding="utf-8")
    try:
        replace_inline_images(html, a.html, None)
    except ValueError:
        out.update(error=_IMAGE_HINT, notSubmitted=True)
        print(json.dumps(out, ensure_ascii=False))
        return 1
    title = a.title[:64]
    digest = (a.digest or "")[:120]
    author = a.author or ""
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(MP_HOME, wait_until="commit", timeout=60000)
            page.wait_for_timeout(1500)
            token = _extract_token(page.url)
            if not token:
                out["error"] = "未登录 mp 后台，请先 login 扫码"
                print(json.dumps(out, ensure_ascii=False))
                return 1
            info = _editor_ctx(page, token)
            expected = getattr(a, "expected_account_fingerprint", None)
            fingerprint = _account_fingerprint(info.get("user_name"))
            if expected and fingerprint != expected:
                out["error"] = "公众号登录身份已变化或无法核对。已停止存稿，未上传素材。"
                out["notSubmitted"] = True
                print(json.dumps(out, ensure_ascii=False))
                return 1
            if not info.get("ticket"):
                out["error"] = "未取到上传 ticket（编辑器页结构可能变化）"
                print(json.dumps(out, ensure_ascii=False))
                return 1

            # 上传素材统一走 filetransfer?action=upload_material&writetype=doublewrite
            # （真实编辑器用的接口；uploadimg2cdn 在会话模式下常返回 errcode -1 / invalid referrer，
            #  且响应里的 cdn_url 才是新版编辑器识别封面/正文图所需的字段）
            def _upload_material(fpath, mime):
                svr = str(int(_t.time() * 1000))
                u = (f"https://mp.weixin.qq.com/cgi-bin/filetransfer?action=upload_material&f=json&scene=8"
                     f"&writetype=doublewrite&groupid=1&ticket_id={info['user_name']}&ticket={info['ticket']}"
                     f"&svr_time={svr}&token={token}&lang=zh_CN")
                rr = page.request.post(u, multipart={
                    "file": {"name": fpath.name, "mimeType": mime, "buffer": fpath.read_bytes()}},
                    headers={"Referer": page.url}, max_redirects=0)
                try:
                    result = rr.json()
                    if getattr(rr, "status", 200) == 200 and isinstance(result, dict):
                        return result
                except Exception:
                    pass
                return {"base_resp": {"ret": -1}}

            # 1) 上传封面为永久素材
            cover = Path(a.cover)
            up = _upload_material(cover, "image/png" if cover.suffix.lower() == ".png" else "image/jpeg")
            content = up.get("content")
            if isinstance(content, str):
                thumb_media_id = content            # filetransfer 直接返回 media_id 字符串
            elif isinstance(content, dict):
                thumb_media_id = content.get("media_id", "")
            else:
                thumb_media_id = up.get("media_id", "")
            cover_cdn_url = up.get("cdn_url") or (content.get("cdn_url") if isinstance(content, dict) else "") or ""
            if (str(up.get("base_resp", {}).get("ret", 0)) != "0"
                    or not isinstance(thumb_media_id, str) or not thumb_media_id.strip()):
                out["error"] = "封面上传结果未核实，请核对微信素材，未创建草稿"
                print(json.dumps(out, ensure_ascii=False))
                return 1

            # 1.5) 正文内嵌图片 → 同一 upload_material 接口，取响应 cdn_url 替换 src
            def _upload_content_img(path):
                img = Path(path) if path else None
                if img is None or not img.is_file():
                    return None
                mime = "image/png" if img.suffix.lower() == ".png" else "image/jpeg"
                jj = _upload_material(img, mime)
                if str(jj.get("base_resp", {}).get("ret", 0)) != "0":
                    return None
                c = jj.get("content")
                url = jj.get("cdn_url") or (c.get("cdn_url") if isinstance(c, dict) else None)
                return url if is_wechat_cdn(url) else None

            try:
                html = replace_inline_images(html, a.html, _upload_content_img)
            except ValueError as error:
                out["error"] = str(error)
                print(json.dumps(out, ensure_ascii=False))
                return 1

            # WeChat stores the draft cover separately and normalizes show_cover_pic to 0.
            # Add it to the body once when the saved workspace preview includes a top cover.
            if getattr(a, "show_cover", False):
                if not is_wechat_cdn(cover_cdn_url):
                    out["error"] = "公众号未返回封面图片地址，无法保留置顶排版"
                    print(json.dumps(out, ensure_ascii=False))
                    return 1
                html = article_with_top_cover(html, cover_cdn_url)

            # 2) operate_appmsg 建草稿
            op_url = (f"https://mp.weixin.qq.com/cgi-bin/operate_appmsg?t=ajax-response&sub=create&type=10"
                      f"&token={token}&lang=zh_CN&f=json&ajax=1")
            form = {
                "token": token, "lang": "zh_CN", "f": "json", "ajax": "1",
                "random": str(_t.time())[-6:], "AppMsgId": "", "count": "1",
                "data_seq": "0", "operate_from": "Chrome", "isnew": "1", "articlenum": "1",
                "title0": title, "author0": author, "digest0": digest,
                "content0": html, "sourceurl0": a.source_url or "",
                "show_cover_pic0": "0", "thumb_media_id0": thumb_media_id,
                "shortvideofileid0": "", "copyright_type0": "0", "fileid0": "",
                "need_open_comment0": "0", "only_fans_can_comment0": "0",
                "can_reward0": "0",
            }
            # 新版编辑器封面不再只读 thumb_media_id0，还读 cdn_*_url0；没拿到 cdn_url 就不加（避免传空字符串覆盖）
            if cover_cdn_url:
                form.update({
                    "cdn_url0": cover_cdn_url, "cdn_235_1_url0": cover_cdn_url,
                    "cdn_1_1_url0": cover_cdn_url, "cdn_16_9_url0": cover_cdn_url,
                })
            try:
                r2 = page.request.post(op_url, form=form, max_redirects=0,
                                       headers={"Referer": page.url, "X-Requested-With": "XMLHttpRequest"})
                res = r2.json()
                if getattr(r2, "status", 200) != 200 or not isinstance(res, dict):
                    raise ValueError
            except Exception:
                out["error"] = "建草稿结果未知，请在原公众号核对，勿重复提交"
                print(json.dumps(out, ensure_ascii=False))
                return 1
            ret = res.get("ret", res.get("base_resp", {}).get("ret", -1))
            if str(ret) == "0":
                media_id = str(res.get("appMsgId") or res.get("appmsgid") or res.get("app_id") or "").strip()
                if not media_id:
                    out["error"] = "建草稿成功但未返回草稿 ID"
                    print(json.dumps(out, ensure_ascii=False))
                    return 1
                out["success"] = True
                out["media_id"] = media_id
                if expected:
                    out["accountFingerprint"] = fingerprint
                out["thumb_media_id"] = thumb_media_id
                print(json.dumps(out, ensure_ascii=False))
                return 0
            out["error"] = "未取得有效建稿回执，请在原公众号核对，勿重复提交"
            print(json.dumps(out, ensure_ascii=False))
            return 1
        finally:
            ctx.close()


def cmd_selftest(_a=None):
    raw = json.dumps({
        "publish_page": json.dumps({
            "total_count": 37, "publish_count": 0, "masssend_count": 12,
            "publish_list": [{
                "publish_info": json.dumps({
                    "appmsgex": [{"title": "a", "link": "https://mp.weixin.qq.com/s/x", "read_num": 80, "like_num": 3}],
                }, ensure_ascii=False),
            }],
        }, ensure_ascii=False),
    }, ensure_ascii=False)
    result = dict(EMPTY)
    result["metrics"] = []
    _parse_publish(raw, result)
    assert result["posts"] == 0 and result["publish_metrics"][2]["value"] == 37
    assert result["likes"] == 3, result["likes"]
    assert result["reads"] == 80, result["reads"]
    assert result["likes"] != result["reads"]
    today = datetime.now(_BEIJING).date()
    lst = [{"date": (today - timedelta(days=i + 1)).isoformat(), "scene": 9999,
            "read_uv": 10, "share_uv": 1} for i in range(30)]
    noisy = lst + [{"date": lst[0]["date"], "scene": 1, "read_uv": 99, "share_uv": 9}]
    daily = _daily_totals(noisy)
    week = _tendency_metrics(daily, 7)
    month = _tendency_metrics(daily, 30)
    assert len(daily) == 30, len(daily)
    assert week[0]["value"] == 70 and month[0]["value"] == 300
    missing = _tendency_metrics(noisy[1:], 7, today=today)
    assert missing[0]["value"] is None and missing[0]["subtotal"] == 60 and missing[-1]["value"] == 6
    notes = [{"articleId": key, "title": "同题"} for key in ("a", "b")]
    report = {"notes": notes}
    _merge_article_stats([{"title": "同题", "total_read_uv": 40}, {"title": "同题", "article_id": "b",
                          "total_read_uv": 0, "share_num": 3}], report)
    assert "stat" not in notes[0] and notes[1]["stat"] == "单篇分析 累计阅读人数 0 · 分享次数 3"
    assert len(report["unmatched_articles"]) == 1
    print("weixin_mp_stats selftest ok")
    return 0


def cmd_whoami(a):
    out = {"loggedIn": False, "name": "", "avatar": ""}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(MP_HOME, wait_until="commit", timeout=10000)
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    if _extract_token(page.url):
                        out.update(loggedIn=True, **_account_identity(page))
                        if out["name"] and out["avatar"]:
                            break
                    elif page.query_selector("img.login__type__container__scan__qrcode, img[src*='qrcode']"):
                        break
                    page.wait_for_timeout(500)
                token = _extract_token(page.url)
                out["loggedIn"] = bool(token)
                if token:
                    identity = _editor_ctx(page, token, request_only=True)
                    if _account_fingerprint(identity["user_name"]):
                        out["subject"] = identity["user_name"]
                if not out["loggedIn"] and not page.query_selector(
                        "img.login__type__container__scan__qrcode, img[src*='qrcode']"):
                    out["error"] = "公众号账号页面尚未就绪，请稍后重试"
            finally:
                ctx.close()
    except (MpBrowserUnavailable, ImportError):
        out.update(error="公众号浏览器不可用，原会话待核实", reason="browser_unavailable")
    except Exception:
        out.update(error="公众号会话暂时无法核对，请检查网络或会话占用", reason="unverified")
    print(json.dumps(out, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser(description="微信公众号后台数据回收（mp 管理员会话）")
    sub = ap.add_subparsers(dest="cmd")

    def common(x):
        x.add_argument("--profile-base")
        x.add_argument("--proxy")
        x.add_argument("--no-proxy", action="store_true")
        x.add_argument("--headed", action="store_true")

    lp = sub.add_parser("login")
    common(lp)
    lp.add_argument("--qr-out")
    lp.add_argument("--status-file")
    lp.add_argument("--timeout", type=int, default=240)
    lp.set_defaults(func=cmd_login)

    sp = sub.add_parser("stats")
    common(sp)
    sp.add_argument("--count", type=int, default=20)
    sp.add_argument("--own-account-subject", help="只核对并读取指定公众号原始 ID 的账号总量")
    sp.add_argument("--dump-dir", help="调试：把原始响应落盘")
    sp.set_defaults(func=cmd_stats)

    wp = sub.add_parser("whoami")
    common(wp)
    wp.set_defaults(func=cmd_whoami)

    tp = sub.add_parser("selftest")
    tp.set_defaults(func=cmd_selftest)

    pp = sub.add_parser("publish")
    common(pp)
    pp.add_argument("--confirm-draft", action="store_true", help="已确认将本次图文和封面保存为远端草稿")
    pp.add_argument("--html", required=True, help="已排版的公众号 HTML 文件")
    pp.add_argument("--cover", required=True, help="封面图路径")
    pp.add_argument("--show-cover", action="store_true")
    pp.add_argument("--expected-account-fingerprint")
    pp.add_argument("--title", required=True)
    pp.add_argument("--digest", default="")
    pp.add_argument("--author", default="")
    pp.add_argument("--source-url", default="")
    pp.set_defaults(func=cmd_publish)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
