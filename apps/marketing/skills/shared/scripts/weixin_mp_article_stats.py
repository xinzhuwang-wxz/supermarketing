"""Read one published item's MP report in its named browser profile.

Only the page supplies the request template. The default date range is blocked
before transmission. Only a bounded projection of the selected report leaves
this process, never the template, the session or a raw platform error.
"""
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

import weixin_mp_stats as mp
from weixin_mp_readback import Unconfirmed, _check, _session, _title, stage


REPORT = mp.MP_HOME + "misc/appmsganalysis"
STATIC_HOSTS = {"res.wx.qq.com", "res2.wx.qq.com", "res3.wx.qq.com", "res4.wx.qq.com"}
MAX_PAGES = 5
DIGEST = re.compile("[0-9a-f]{64}")


def _inputs(data):
    with stage("target"):
        if (set(data) != {"profileBase", "fingerprint", "workId", "titleDigest", "start", "end"}
                or not re.fullmatch("[1-9][0-9]{0,30}_[1-9][0-9]{0,2}", data["workId"])
                or not DIGEST.fullmatch(data["titleDigest"])):
            raise ValueError
    with stage("window"):
        start, end = (date.fromisoformat(data[key]) for key in ("start", "end"))
        if (data["start"] != start.isoformat() or data["end"] != end.isoformat()
                or not 0 <= (end - start).days < 31 or end >= datetime.now(mp._BEIJING).date()):
            raise ValueError
    with stage("profile"):
        base = Path(data["profileBase"])
        profile = mp._profile_dir(base)
        scope = Path(os.environ["SUPERMARKETING_WECHAT_AUTH_DIR"])
        if (not scope.is_absolute() or base != scope / "home" / ".easel-browser-profiles"
                or base.parent != Path.home() or profile.resolve() != profile
                or not (profile / "Default").is_dir() or (profile / "Default").is_symlink()
                or (profile / ".easel.lock").is_symlink() or not DIGEST.fullmatch(data["fingerprint"])):
            raise ValueError
    return profile, start, end


def _template(request, page):
    if (request.method != "GET" or request.resource_type not in ("xhr", "fetch")
            or request.frame != page.main_frame or request.redirected_from is not None
            or not request.url.startswith(REPORT + "?")):
        return None
    url = urlsplit(request.url)
    query = parse_qs(url.query, keep_blank_values=True)
    allowed = {"action", "article_source", "begin_timestamp", "end_timestamp", "count",
               "offset", "fingerprint", "token", "lang", "ajax", "f"}
    if (url.fragment or query.keys() - allowed or any(len(v) != 1 for v in query.values())
            or query.get("action") != ["get_article_list"] or query.get("count") != ["10"]
            or query.get("offset") != ["0"] or "article_source" not in query
            or any(not re.fullmatch("[0-9]{10}", query.get(k, [""])[0])
                   for k in ("begin_timestamp", "end_timestamp"))):
        return None
    return query


def _report(ctx, session):
    page = ctx.new_page()
    report = f"{REPORT}?action=report&type=daily_v2&token={session}&lang=zh_CN"

    def restrict(route):
        # Observe the page-generated list request, but do not fetch the default
        # range, user breakdowns, tracking pixels or any other actions.
        req = route.request
        try:
            url = urlsplit(req.url)
            document = req.resource_type == "document" and req.url == report and req.frame == page.main_frame
            script = (req.resource_type == "script" and url.scheme == "https"
                      and url.netloc in STATIC_HOSTS and url.path.endswith(".js"))
            if req.method == "GET" and (document or script):
                response = route.fetch(max_redirects=0, timeout=10000)
                if response.status == 200 and response.url == req.url:
                    route.fulfill(response=response)
                    return
        except Exception:
            pass
        route.abort()

    ctx.route("**/*", restrict)
    try:
        with page.expect_request(lambda req: bool(_template(req, page)), timeout=20000) as captured:
            response = page.goto(report, wait_until="domcontentloaded", timeout=18000)
            if response is None or response.status != 200 or page.url != report:
                raise ValueError
        return _template(captured.value, page)
    finally:
        page.close()


def _stamp(day, original):
    # The Web date picker keeps a time of day on both selected dates.
    clock = datetime.fromtimestamp(int(original), mp._BEIJING).time()
    return int(datetime.combine(day, clock, mp._BEIJING).timestamp())


def _trend_date(value):
    if isinstance(value, str) and re.fullmatch("[0-9]{8}_[0-9, ]*", value):
        try:
            return date.fromisoformat(value[:8]).isoformat()
        except ValueError:
            pass
    return None


def _project(row, data):
    if _title(row.get("title"), data["titleDigest"]) is not True:
        raise Unconfirmed("title")
    with stage("metrics"):
        uv = row["total_read_uv"]
        ref = row["ref_date"]
        if (type(uv) is not int or uv < 0 or not re.fullmatch("[0-9]{4}/[0-9]{2}/[0-9]{2}", ref)
                or date.fromisoformat(ref.replace("/", "-")).isoformat() > data["end"]):
            raise ValueError
        # Neither publication date nor the unlabeled trend marker proves
        # the reporting cutoff. Never calculate UV from daily counts.
        return {"status": "observed", "workId": data["workId"], "titleMatched": True,
                "source": "get_article_list", "total_read_uv": uv, "ref_date": ref,
                "trendDate": _trend_date(row.get("tendency_list")), "lastDayCovered": None,
                "reportingComplete": None}


def _lookup(request, query, data, start, end):
    begin_stamp = _stamp(start, query["begin_timestamp"][0])
    end_stamp = _stamp(end, query["end_timestamp"][0])
    if end_stamp < begin_stamp:
        raise Unconfirmed("window")
    match = None
    offset = 0
    for number in range(1, MAX_PAGES + 1):
        params = dict(query, begin_timestamp=begin_stamp, end_timestamp=end_stamp, offset=offset)
        url = REPORT + "?" + urlencode(params, doseq=True)
        response = request.get(url, timeout=9000, max_redirects=0)
        if (response.status != 200 or response.url != url
                or response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
            raise Unconfirmed("page")
        obj = response.json()
        rows = obj["article_list"]
        following = obj["next_offset"]
        if (str(obj["base_resp"]["ret"]) != "0" or not isinstance(rows, list) or len(rows) > 10
                or type(following) is not int or (following and (not rows or following != offset + len(rows)))):
            raise Unconfirmed("page")
        for row in rows:
            if f'{row["msg_id"]}_{row["item_idx"]}' != data["workId"]:
                continue
            if match is not None:
                raise Unconfirmed("ambiguous")
            match = _project(row, data)
        if not following:
            if match is None:
                raise Unconfirmed("not_found")
            return {**match, "pages": number, "start": start.isoformat(), "end": end.isoformat(),
                    "timezone": "Asia/Shanghai", "begin_timestamp": begin_stamp, "end_timestamp": end_stamp}
        offset = following
    raise Unconfirmed("page_limit")


def inspect_session(ctx, data, start, end):
    with stage("session"):
        session = _session(ctx.request)
    with stage("identity"):
        _check(ctx.request, session, data["fingerprint"])
    try:
        with stage("report"):
            query = _report(ctx, session)
        with stage("page"):
            return _lookup(ctx.request, query, data, start, end)
    finally:
        with stage("recheck"):
            _check(ctx.request, session, data["fingerprint"])


def run(data):
    profile, start, end = _inputs(data)
    from playwright.sync_api import sync_playwright

    with stage("browser"), sync_playwright() as playwright:
        with stage("busy"):
            lock = mp._lock_profile(profile)
        try:
            ctx = playwright.chromium.launch_persistent_context(
                str(profile), headless=True, locale="zh-CN", timezone_id="Asia/Shanghai",
                service_workers="block", args=["--disable-background-networking", "--no-first-run"],
            )
            try:
                return inspect_session(ctx, data, start, end)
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
        print("runner")
