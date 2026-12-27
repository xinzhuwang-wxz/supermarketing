"""Synthetic MP report only. No authenticated profiles or network."""
from datetime import date, datetime
from hashlib import sha256
import importlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest


@pytest.fixture
def stats(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "skills/shared/scripts"))
    return importlib.import_module("weixin_mp_article_stats")


DATA = {"fingerprint": "a" * 64, "profileBase": "/unused", "workId": "123_2",
        "titleDigest": sha256(b"A&B").hexdigest(), "start": "2020-01-01", "end": "2020-01-31"}
ROW = {"msg_id": 123, "item_idx": 2, "title": "A&amp;B", "ref_date": "2020/01/02",
       "total_read_uv": 7, "tendency_list": "20200131_7,7,7"}
QUERY = ("?action=get_article_list&article_source=0&count=10&offset=0&begin_timestamp=1577812335"
         "&end_timestamp=1580404335&fingerprint=private&token=123")


def template(stats, suffix=QUERY, method="GET"):
    req = SimpleNamespace(method=method, resource_type="xhr", frame=1, redirected_from=None,
                          url=stats.REPORT + suffix)
    return stats._template(req, SimpleNamespace(main_frame=1))


def session(stats, monkeypatch, pages, *, status=200, ret=0, switch=False):
    checks, urls = [], []

    def check(request, session, fp):
        checks.append(fp)
        if switch and len(checks) == 2:
            raise ValueError("private")

    def get(url, **options):
        assert options == {"timeout": 9000, "max_redirects": 0}
        assert url.startswith(stats.REPORT + "?")
        urls.append(parse_qs(urlsplit(url).query))
        page = pages[len(urls) - 1]
        if isinstance(page, Exception):
            raise page
        rows, offset = page
        obj = {"base_resp": {"ret": ret}, "article_list": rows, "next_offset": offset}
        return SimpleNamespace(status=status, headers={"content-type": "application/json; charset=UTF-8"},
                               url=url, json=lambda: obj)

    monkeypatch.setattr(stats, "_session", lambda request: "123")
    monkeypatch.setattr(stats, "_check", check)
    monkeypatch.setattr(stats, "_report", lambda ctx, session: template(stats))
    ctx = SimpleNamespace(request=SimpleNamespace(get=get))
    try:
        result = stats.inspect_session(ctx, DATA, date(2020, 1, 1), date(2020, 1, 31))
        return result, urls
    finally:
        assert checks == [DATA["fingerprint"]] * 2
        assert len(urls) <= 5


def test_exact_item_preserves_filter_and_does_not_sum_or_infer_cutoff(stats, monkeypatch):
    other = dict(ROW, item_idx=1, title="A&B", total_read_uv=54)
    result, urls = session(stats, monkeypatch, [([dict(other, msg_id=i + 121) for i in range(10)], 10),
                                               ([ROW], 0)])
    assert result == {"status": "observed", "workId": "123_2", "titleMatched": True,
                      "total_read_uv": 7, "ref_date": "2020/01/02", "trendDate": "2020-01-31",
                      "lastDayCovered": None, "reportingComplete": None, "pages": 2,
                      "start": "2020-01-01", "end": "2020-01-31", "timezone": "Asia/Shanghai",
                      "source": "get_article_list", "begin_timestamp": 1577812335, "end_timestamp": 1580404335}
    assert "private" not in json.dumps(result)
    assert [q["offset"] for q in urls] == [["0"], ["10"]]
    assert all(q["fingerprint"] == ["private"] and q["article_source"] == ["0"] for q in urls)
    stamp = stats._stamp(date(2020, 2, 1), urls[0]["begin_timestamp"][0])
    assert datetime.fromtimestamp(stamp, stats.mp._BEIJING).isoformat() == "2020-02-01T01:12:15+08:00"


@pytest.mark.parametrize("trend", ["", None, "20200132_1,5", "unknown"])
def test_missing_trends_are_unknown_and_explicit_uv_zero_is_valid(stats, monkeypatch, trend):
    result, _ = session(stats, monkeypatch, [([dict(ROW, total_read_uv=0, tendency_list=trend)], 0)])
    assert result["trendDate"] is None and result["lastDayCovered"] is None and result["total_read_uv"] == 0


@pytest.mark.parametrize("pages,options,reason", [
    ([([], 0)], {}, "not_found"),
    ([([dict(ROW, item_idx=1)], 0)], {}, "not_found"),
    ([([ROW], 1), ([ROW], 0)], {}, "ambiguous"),
    ([([dict(ROW, title="changed")], 0)], {}, "title"),
    ([([dict(ROW, total_read_uv=None)], 0)], {}, "metrics"),
    ([([dict(ROW, total_read_uv=False)], 0)], {}, "metrics"),
    ([([dict(ROW, total_read_uv=-1)], 0)], {}, "metrics"),
    ([([dict(ROW, ref_date="2020/13/01")], 0)], {}, "metrics"),
    ([([ROW], 0)], {"status": 302}, "page"),
    ([([ROW], 0)], {"ret": 1}, "page"),
    ([([ROW], 0)], {"switch": True}, "recheck"),
    ([([ROW], 1), ([dict(ROW, item_idx=1)], 1)], {}, "page"),
    ([([dict(ROW, msg_id=i)], i + 1) for i in range(6)], {}, "page_limit"),
])
def test_closed_errors(stats, monkeypatch, pages, options, reason):
    with pytest.raises(stats.Unconfirmed, match=f"^{reason}$"):
        session(stats, monkeypatch, pages, **options)


def test_template_is_only_the_observed_report_action(stats):
    assert template(stats)
    assert not template(stats, method="POST")
    for suffix in (QUERY + "&action=get_user", QUERY + "&extra=2", QUERY.replace("count=10", "count=50"),
                   QUERY.replace("get_article_list", "get_person"), "/other" + QUERY, QUERY + "#test"):
        assert not template(stats, suffix)


def test_scope_and_input_bounds(stats, monkeypatch, tmp_path):
    root = tmp_path.resolve()
    base = root / "home/.easel-browser-profiles"
    profile = base / "WeixinMpProfile"
    (profile / "Default").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(base.parent))
    monkeypatch.setenv("SUPERMARKETING_WECHAT_AUTH_DIR", str(root))
    data = dict(DATA, profileBase=str(base))
    assert stats._inputs(data)[0] == profile
    assert stats._inputs(dict(data, start=data["end"]))[1] == date(2020, 1, 31)
    for change in ({"end": "2020-02-01"}, {"start": "2020-02-01"}, {"end": "20200102"},
                   {"start": "2999-01-01", "end": "2999-01-01"}, {"workId": "123"},
                   {"profileBase": str(root)}, {"titleDigest": "x"}, {"url": stats.REPORT}):
        with pytest.raises(stats.Unconfirmed):
            stats._inputs(dict(data, **change))
    (profile / ".easel.lock").symlink_to(root / "unrelated")
    with pytest.raises(stats.Unconfirmed, match="profile"):
        stats._inputs(data)


def test_report_observes_list_without_sending_default_query(stats, monkeypatch):
    """Exercise real browser events against synthetic HTML in an offline context."""
    from playwright.sync_api import Error, Route, sync_playwright

    sent = []

    def fetch(route, **options):
        assert options["max_redirects"] == 0
        sent.append(route.request.url)
        return SimpleNamespace(url=route.request.url, status=200)

    fulfill = Route.fulfill

    def synthetic(route, *, response):
        html = f"""<script>
          fetch('/misc/appmsganalysis?action=get_person');
          fetch('/misc/appmsganalysis?action=edit', {{method:'POST'}});
          fetch('/misc/appmsganalysis{QUERY}');
        </script>"""
        fulfill(route, status=200, content_type="text/html", body=html)

    monkeypatch.setattr(Route, "fetch", fetch)
    monkeypatch.setattr(Route, "fulfill", synthetic)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium not installed")
            raise
        try:
            ctx = browser.new_context(offline=True, service_workers="block")
            assert stats._report(ctx, "123") == template(stats)
            assert not ctx.pages
        finally:
            browser.close()
    assert sent == [stats.REPORT + "?action=report&type=daily_v2&token=123&lang=zh_CN"]


@pytest.mark.parametrize("error", [
    TimeoutError("private"),
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "private"),
    json.JSONDecodeError("private", "", 0),
])
def test_later_failure_discards_earlier_match(stats, monkeypatch, error):
    with pytest.raises(stats.Unconfirmed, match="^page$"):
        session(stats, monkeypatch, [([ROW], 1), error])


@pytest.mark.parametrize("payload", [b'{"workId":"\xffprivate"}', b'{"workId":'])
def test_bad_stdin_never_prints_partial_facts_or_diagnostics(stats, payload):
    result = subprocess.run([sys.executable, stats.__file__], input=payload,
                            capture_output=True, check=True, timeout=10)
    assert result.stdout in {b"runner\n", b"target\n"} and not result.stderr


def test_lock_and_profile_closed_on_report_timeout(stats, monkeypatch, tmp_path):
    from playwright import sync_api

    root = tmp_path.resolve()
    base = root / "home/.easel-browser-profiles"
    profile = base / "WeixinMpProfile"
    (profile / "Default").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(base.parent))
    monkeypatch.setenv("SUPERMARKETING_WECHAT_AUTH_DIR", str(root))
    data = dict(DATA, profileBase=str(base))
    calls = []

    def launch(path, **options):
        assert Path(path) == profile and options["headless"] and options["service_workers"] == "block"
        calls.append("open")
        return SimpleNamespace(request=None, close=lambda: calls.append("close"))

    def timeout(ctx, session):
        raise TimeoutError("private")

    monkeypatch.setattr(sync_api.BrowserType, "launch_persistent_context",
                        lambda self, *a, **kw: launch(*a, **kw))
    monkeypatch.setattr(stats, "_session", lambda request: "123")
    monkeypatch.setattr(stats, "_check", lambda *args: calls.append("identity"))
    monkeypatch.setattr(stats, "_report", timeout)
    lock = stats.mp._lock_profile(profile)
    try:
        with pytest.raises(stats.Unconfirmed, match="^busy$"):
            stats.run(data)
        assert not calls
    finally:
        stats.mp._unlock_profile(lock)
    with pytest.raises(stats.Unconfirmed, match="^report$"):
        stats.run(data)
    assert calls == ["open", "identity", "identity", "close"]
    stats.mp._unlock_profile(stats.mp._lock_profile(profile))
