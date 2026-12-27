"""One bounded, read-only check using the supplied named profile. No editor or page JS."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlsplit

import weixin_mp_stats as mp


class Unconfirmed(ValueError):
    """Expose only a closed set of stages across the runner boundary."""


@contextmanager
def stage(name):
    try:
        yield
    except Unconfirmed:
        raise
    except Exception:
        raise Unconfirmed(name) from None


def _get(request, path):
    response = request.get(mp.MP_HOME + path, timeout=9000, max_redirects=0)
    if response.status != 200:
        raise ValueError
    return response.text()


def _session(request):
    response = request.get(mp.MP_HOME, timeout=9000, max_redirects=0)
    if response.status in (301, 302, 303, 307, 308):
        destination = urljoin(mp.MP_HOME, response.headers["location"])
    elif response.status == 200:
        links = set(re.findall(r"""(/cgi-bin/home\?[^"'\s<>]+)""", unescape(response.text())))
        if len(links) != 1:
            raise ValueError
        destination = urljoin(mp.MP_HOME, links.pop())
    else:
        raise ValueError
    token = mp._extract_token(destination)
    if not token or urlsplit(destination).path != "/cgi-bin/home":
        raise ValueError
    return token


def _check(request, token, expected):
    html = _get(request, f"cgi-bin/home?t=home/index&token={token}&lang=zh_CN")
    subjects = set(re.findall(r"""\buser_name["']?\s*[:=]\s*["'](gh_\w+)["']""", html))
    if len(subjects) != 1 or mp._account_fingerprint(subjects.pop()) != expected:
        raise ValueError


def _object(raw):
    obj = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def _title(title, expected):
    if isinstance(title, str) and title:
        return any(sha256(value.encode()).hexdigest() == expected for value in (title, unescape(title)))
    return None


def _publication(info, details, expected):
    # appmsgid identifies a published message, not its originating draft.
    articles = info.get("appmsgex")
    if ((details and str(details.get("publish_status")) != "200") or not isinstance(articles, list)
            or len(articles) != 1 or not isinstance(articles[0], dict)):
        return {"status": "unconfirmed", "reason": "publication_id"}
    article = articles[0]
    work = str(article.get("aid"))
    message = str(article.get("appmsgid"))
    if (not re.fullmatch("[1-9][0-9]{0,30}", message) or work != message + "_1"
            or str(article.get("itemidx")) != "1"):
        return {"status": "unconfirmed", "reason": "publication_id"}
    deleted = {"0": False, "1": True, "False": False, "True": True}.get(str(article.get("is_deleted")))
    same = _title(article.get("title"), expected)
    if not details:
        sent = info.get("sent_result") or {}
        progress = info.get("sent_status") or {}
        total = str(progress.get("total"))
        seconds = str((info.get("sent_info") or {}).get("time"))
        if (str(sent.get("msg_status")) != "2" or str(progress.get("progress")) != "100"
                or str(progress.get("fail")) != "0" or not re.fullmatch("[1-9][0-9]*", total)
                or str(progress.get("succ")) != total
                or deleted is not False or not re.fullmatch("[1-9][0-9]{9}", seconds)):
            return {"status": "unconfirmed", "reason": "sent_hint", "titleMatched": same}
        return {"status": "sent", "workId": work, "sentAt": datetime.fromtimestamp(
            int(seconds), timezone.utc).isoformat(), "deleted": False, "titleMatched": same}
    seconds = str(details.get("create_time"))
    recorded = (datetime.fromtimestamp(int(seconds), timezone.utc).isoformat()
                if re.fullmatch("[1-9][0-9]{9}", seconds) else None)
    result = {"status": "deleted" if deleted else "published", "workId": work,
              "publishedAt": recorded, "deleted": deleted, "titleMatched": same}
    if deleted is False:
        url = urlsplit(unescape(str(article.get("link", ""))))
        if (url.scheme == "https" and url.netloc == "mp.weixin.qq.com"
                and re.fullmatch("/s/[a-zA-Z0-9_-]{12,80}", url.path)):
            result["articleUrl"] = "https://mp.weixin.qq.com" + url.path
    return result


def project_page(raw, kind, targets, begin):
    """Project one page onto authorized {original draft ID: title digest} targets."""
    obj = _object(raw)
    if str(obj["base_resp"]["ret"]) != "0":
        raise ValueError
    drafts = kind == "drafts"
    page = _object(obj["app_msg_info" if drafts else "publish_page"])
    rows = page["item" if drafts else "publish_list"]
    if not isinstance(rows, list) or len(rows) > 10:
        raise ValueError
    matches, ids, unknown = {}, [], False
    for row in rows:
        try:
            if drafts:
                key = str(row["app_id"])
            else:
                info = _object(row["publish_info"])
                details = _object(info.get("publish_info") or {})
                key = str(details["draft_msgid"] if details else info["copy_appmsg_id"])
            if not re.fullmatch("[1-9][0-9]{0,30}", key):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            unknown = True
            continue
        ids.append(key)
        if key not in targets:
            continue
        try:
            if key in matches:
                raise ValueError
            if drafts:
                title = row.get("title")
                if not title and isinstance(row.get("multi_item"), list) and len(row["multi_item"]) == 1:
                    title = row["multi_item"][0].get("title")
                same = _title(title, targets[key])
                matches[key] = {"status": "changed" if same is False else "present", "titleMatched": same}
            else:
                matches[key] = _publication(info, details, targets[key])
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            matches[key] = {"status": "unconfirmed", "reason": "draft_id" if drafts else "publication_id"}
    total = page.get("file_cnt" if drafts else "total_count")
    more = bool(rows) and (begin + len(rows) < int(total) if str(total).isdigit() else len(rows) == 10)
    offset = None
    if more:
        if drafts:
            value = page.get("next_offset")
            if str(value).isdigit() and int(value) > begin:
                offset = int(value)
            else:
                unknown = True
        else:
            offset = begin + 10
    signature = sha256(json.dumps(ids).encode()).digest() if ids else None
    return matches, unknown, offset, signature


def _lookup(request, token, targets):
    remaining = dict(targets)
    results = {}
    pages = {"draftPages": [], "publicationPages": []}
    issue = None

    def history():
        return {key: list(value) for key, value in pages.items()}

    for kind, page_key, endpoint in (
        ("drafts", "draftPages", "cgi-bin/appmsg?action=list_card&type=77"),
        ("publications", "publicationPages", "cgi-bin/appmsgpublish?sub=list&sub_action=list_ex"),
    ):
        seen = set()
        begin = 0
        for number in range(1, 6):
            suffix = f"&begin={begin}&count=10&token={token}&lang=zh_CN&f=json&ajax=1"
            try:
                page = project_page(_get(request, endpoint + suffix), kind, remaining, begin)
            except Exception:
                return {**results, **{key: {**history(), "status": "unconfirmed", "reason": kind}
                                     for key in remaining}}
            matches, unknown, begin, ids = page
            if ids and ids in seen:
                issue = kind
                break
            seen.add(ids)
            pages[page_key].append(number)
            for key, value in matches.items():
                results[key] = {**history(), **value}
                del remaining[key]
            if not remaining:
                return results
            if unknown:
                issue = "draft_id" if kind == "drafts" else "publication_id"
            if begin is None:
                break
    missing = {"status": "unconfirmed", "reason": issue} if issue else {"status": "not_found"}
    return {**results, **{key: {**history(), **missing} for key in remaining}}


def inspect_session(request, fingerprint, targets):
    with stage("session"):
        token = _session(request)
    with stage("identity"):
        _check(request, token, fingerprint)
    result = _lookup(request, token, targets)
    with stage("recheck"):
        _check(request, token, fingerprint)
    return result


def run(data):
    from playwright.sync_api import sync_playwright

    base = Path(data["profileBase"])
    targets = data["targets"]
    profile = mp._profile_dir(base)
    scope = Path(os.environ["SUPERMARKETING_WECHAT_AUTH_DIR"])
    if (not scope.is_absolute() or base != scope / "home" / ".easel-browser-profiles"
            or base.parent != Path.home() or profile.resolve() != profile
            or not (profile / "Default").is_dir() or (profile / "Default").is_symlink()
            or not isinstance(targets, dict) or not 1 <= len(targets) <= 50
            or not re.fullmatch("[a-f0-9]{64}", data["fingerprint"])
            or any(not re.fullmatch("[1-9][0-9]{0,30}", key) or not re.fullmatch("[a-f0-9]{64}", digest)
                   for key, digest in targets.items())):
        raise Unconfirmed("profile")
    with stage("browser"), sync_playwright() as playwright:
        with stage("busy"):
            lock = mp._lock_profile(profile)
        try:
            ctx = playwright.chromium.launch_persistent_context(
                str(profile), headless=True, locale="zh-CN", service_workers="block",
                java_script_enabled=False, args=["--disable-background-networking", "--no-first-run"],
            )
            try:
                return inspect_session(ctx.request, data["fingerprint"], targets)
            finally:
                ctx.close()
        finally:
            mp._unlock_profile(lock)


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin))))
    except Unconfirmed as failure:
        print(str(failure))
    except Exception:
        # Never return a platform response, token, profile path or exception detail.
        print("runner")
