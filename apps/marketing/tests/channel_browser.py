"""Run manually with the marketing venv after a frontend build. No external requests."""

import contextlib
from uuid import uuid4
from zipfile import ZipFile
from hashlib import sha256
import json
from importlib import import_module
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright

LOCAL_HTTP = build_opener(ProxyHandler({}))


def isolated_app():
    """Keep Web settings writes inside the disposable server's private home."""
    root = Path.home()
    if (
        Path(os.environ["SUPERMARKETING_OPERATIONS_DIR"]) != root / "operations"
        or not (root / ".browser-smoke").is_file()
    ):
        raise RuntimeError("Use a temporary browser test home")
    from web import app as web

    web.ENV_FILE = root / ".env"
    module, name = os.environ["TEST_APP"].split(":")
    target = getattr(import_module(module), name)
    return target if target is web.app else target()


@contextlib.contextmanager
def server(root, app="web.app:app", *, runtime=None):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        (root / ".browser-smoke").touch()
        env = {
            "SUPERMARKETING_RUN_FIXTURES": "1",
            "TEST_APP": app,
            "HOME": str(root),
            "PATH": os.defpath,
            "XDG_STATE_HOME": str(root / "private"),
            "EASEL_PORT": str(port),
            "SUPERMARKETING_RUNTIME_DIR": str(runtime or root / "runtime"),
            "SUPERMARKETING_OPERATIONS_DIR": str(root / "operations"),
            "SUPERMARKETING_OUTPUTS_DIR": str(root / "outputs"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "SUPERMARKETING_LEAD_RADAR_SOURCE_DIR": str(root),
        }
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tests.channel_browser:isolated_app",
                "--factory",
                "--fd",
                str(sock.fileno()),
                "--log-level",
                "warning",
            ],
            cwd=Path(__file__).resolve().parents[1],
            pass_fds=[sock.fileno()],
            env=env,
        ) as proc:
            try:
                url = f"http://127.0.0.1:{port}"
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError("marketing Web exited")
                    try:
                        with LOCAL_HTTP.open(
                            url + "/api/lead-radar/settings", timeout=1
                        ) as response:
                            if response.status == 200:
                                break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("marketing Web startup timeout")
                print("Isolated localhost port:", port, flush=True)
                yield url
            finally:
                proc.terminate()



LINKS = {
    "xiaohongshu": "www.xiaohongshu.com/explore/{:024d}",
    "douyin": "www.douyin.com/video/{}",
    "kuaishou": "www.kuaishou.com/short-video/offline{}",
    "weixin-channels": "channels.weixin.qq.com/web/pages/feed?id=offline{}",
    "zhihu": "zhuanlan.zhihu.com/p/{}",
    "juejin": "juejin.cn/post/{}",
    "twitter-x": "x.com/offline/status/{}",
    "toutiao": "www.toutiao.com/article/{}",
    "bilibili": "www.bilibili.com/video/BVoffline{}",
    "wechat-oa": "mp.weixin.qq.com/s/offline{}",
}


def fixture_app():
    from easel.creative_versions import CreativeStore
    from easel.marketing_signals import signal_database
    from easel.node_context import NodeContext
    from easel.operating_accounts import AccountDirectory
    from easel.channel_rehearsal import enabled
    from web.app import app, LOGIN_RUNNERS

    home = Path.home()
    directory = AccountDirectory(None)
    assert enabled(directory)
    # Synthetic upstream context only. Reviews, export, schedules and confirmations use the product.
    CreativeStore.valid = lambda *_: {"ready": True, "inputs": []}
    NodeContext.recover = lambda *_, **kwargs: {"ready": True, "inputs": []}
    if (home / "slots.json").exists():
        return app
    grants = {}
    slots = {}
    for i, (platform, slot) in enumerate(
        [("xiaohongshu", "A"), ("xiaohongshu", "B")]
        + [(p, "C" if p == "wechat-oa" else p + "-target") for p in list(LINKS)[1:]]
        + [(p, p + "-other") for p in list(LINKS)[1:]],
        1,
    ):
        account = directory.command(
            str(uuid4()),
            dict(action="create", platform=platform, displayName="演练" + slot),
            LOGIN_RUNNERS,
        )
        a = account["accountId"]
        grant = "invalid-fixture-" + slot
        subject = "offline-" + slot
        grants[grant] = dict(
            mode="simulation",
            subject=subject,
            platform=platform,
            expires=time.time() + 3600,
            actions=["identity", "collect", "publish"],
        )
        (directory.root / "authorized-bindings.json").write_text(json.dumps(grants))
        directory.command(
            str(uuid4()),
            dict(
                action="bind",
                accountId=a,
                generation=0,
                revision=account["revision"],
                grantId=grant,
            ),
            LOGIN_RUNNERS,
        )
        identity = directory.resolve(a, 1, "identity")
        if slot.endswith("-other"):
            (identity.directory / "rehearsal.json").write_text(
                json.dumps(
                    dict(
                        mode="simulation",
                        credential="invalid-fixture-" + a,
                        accountId=a,
                        platform=platform,
                        generation=1,
                        subject=subject,
                    )
                )
            )
            continue
        campaign, work = str(uuid4()), str(uuid4())
        title = "折纸指南" + slot
        with signal_database(directory.root) as db:
            db.execute(
                "INSERT INTO campaign VALUES(?,NULL,?,'试读',100,'2030-01-01','阅读',1)",
                (campaign, title),
            )
            db.execute("INSERT INTO work_ref VALUES(?,?,?)", (work, campaign, title))
        store = CreativeStore(directory)
        with store.db() as db:
            db.execute(
                "INSERT INTO allocation_work VALUES(?,NULL,?,'ready','')", (work, a)
            )
            db.execute(
                "INSERT INTO allocation_reservation VALUES(?,?,?,?,?,?,?,?)",
                (str(uuid4()), work, campaign, a, platform, "2030-01-01", 100, 2),
            )
            body = dict(
                title=title,
                paragraphs=["先对折"],
                format="cards",
                sourceRun={"manifestId": "fixture"},
                policy="manual",
            )
            vid = store.persist(
                db,
                work,
                a,
                None,
                None,
                body,
                {"body": ("body.txt", "text/plain", "先对折".encode())},
            )
        link = "https://" + LINKS[platform].format(i)
        sample = dict(
            mode="simulation",
            credential="invalid-fixture-" + a,
            accountId=a,
            platform=platform,
            subject=subject,
            generation=1,
            workId=work,
            versionId=vid,
            workLink=link,
            metrics={
                "阅读"
                if platform in ("wechat-oa", "toutiao", "zhihu", "juejin")
                else "播放或浏览": i,
                "评论": 1,
                "分享": 0,
                "收藏": None,
            },
            window=["2026-12-25T00:00:00+08:00", "2026-12-26T00:00:00+08:00"],
            comment="折好后如何保存？",
        )
        (identity.directory / "rehearsal.json").write_text(json.dumps(sample))
        sample.pop("credential")
        slots[slot] = {**sample, "campaign": campaign}
    (home / "slots.json").write_text(json.dumps(slots))
    return app


def button(parent, name):
    return parent.get_by_role("button", name=name, exact=True)


def submit(page, button, url):
    with page.expect_response(
        lambda r: r.url.endswith(url) and r.request.method == "POST"
    ) as saved:
        button.click()
    assert saved.value.ok, saved.value.text()
    return saved.value.json()


def exercise(page, url, x):
    a = x["accountId"]
    assert page.request.post(url + f"/api/operating-accounts/{a}/select").ok
    page.goto(url + "/#/accounts")
    button(page, "连接与授权").click()
    if x["subject"] == "offline-A":
        fixture = root / "operations" / "bindings" / a / "1" / "rehearsal.json"
        old = fixture.read_text()
        fixture.write_text(json.dumps({**json.loads(old), "subject": "offline-B"}))
        with page.expect_response("**/commands") as rejected:
            button(page, "核对本机授权").click()
        assert rejected.value.status == 409
        fixture.write_text(old)
        x["wrongSubject"] = rejected.value.json()
    x["identity"] = submit(page, button(page, "核对本机授权"), "/commands")
    assert (
        x["identity"]["subject"] == x["subject"]
        and x["identity"]["verificationMode"] == "simulation"
    )
    page.goto(
        url
        + "/#/ideas/campaign/"
        + x["campaign"]
        + "/"
        + x["workId"]
        + "/"
        + x["versionId"]
    )
    tools = page.get_by_role("navigation", name="作品操作")
    button(tools, "审稿").click()
    form = page.locator("form").filter(has=button(page, "提交版本审阅"))
    form.locator("[name=decision]").select_option("approve")
    form.locator("[name=actor]").fill("模拟审稿员")
    form.locator("[name=note]").fill("正文已校对")
    x["review"] = submit(page, button(form, "提交版本审阅"), "/reviews")
    button(tools, "交付").click()
    panel = page.locator(".manual-creative-delivery")
    button(panel, "生成交接包").click()
    with page.expect_download() as archive:
        panel.get_by_role("link", name="下载交接包", exact=True).click()
    with ZipFile(archive.value.path()) as z:
        assert "先对折".encode() in [z.read(k) for k in z.namelist()]
    x["zip"] = sha256(archive.value.path().read_bytes()).hexdigest()
    panel.get_by_label("人工记录人").fill("模拟编辑")
    panel.get_by_label("交付接收人").fill("模拟值班员")
    button(panel, "确认已交接").click()
    panel.get_by_label("本机演练", exact=True).check()
    panel.get_by_label("人工记录人").fill("模拟值班员")
    button(panel, "保存演练记录").click()
    panel.get_by_label("补记作品链接地址").fill(x["workLink"])
    panel.get_by_label("人工记录人").fill("模拟值班员")
    with page.expect_response(
        lambda r: r.request.method == "POST" and "deliveries" in r.url
    ) as saved:
        button(panel, "补记作品链接").click()
    x["manual"] = saved.value.json()
    assert x["manual"]["simulation"] and x["manual"]["archiveSha256"] == x["zip"]
    expect(panel.get_by_text("作品链接已保存", exact=True)).to_be_visible()
    page.goto(url + "/#/calendar")
    button(page, "已审作品排期").click()
    cal = page.locator(".approved-schedules")
    actions = (
        ["draft", "submit"]
        if x["platform"] == "toutiao"
        else ["draft"]
        if x["platform"] == "wechat-oa"
        else ["submit"]
    )
    for n, action in enumerate(actions):
        if n:
            button(cal, "安排已审作品").click()
        cal.get_by_label("排期动作").select_option(action)
        cal.get_by_label("渠道演练").select_option("after_accept")
        cal.get_by_label("到期时间", exact=True).fill(
            (datetime.now(timezone.utc) - timedelta(seconds=n + 10)).strftime(
                "%Y-%m-%dT%H:%M:%S"
            )
        )
        schedule = submit(page, button(cal, "保存作品排期"), "/creative-calendar")
        x[action] = schedule
        article = cal.locator('[data-schedule="' + schedule["scheduleId"] + '"]')
        pending = submit(page, button(article, "检查到期"), "/trigger")
        assert pending["state"] == "unknown" and pending["writeBarrier"]
        x[action + "Pending"] = pending
        x[action + "Lookup"] = submit(page, button(article, "核查原操作"), "/reconcile")
        with page.expect_response("**/rehearsal") as result:
            button(article, "查回模拟回执和作品").click()
        assert result.value.ok, result.value.text()
        data = result.value.json()
        assert data["submissions"] == 1 and data["metrics"] == x["metrics"]
        if action == "draft":
            assert data["draftId"] and not data["publishedByOperation"]
        if n == len(actions) - 1:
            article.get_by_label("模拟回复", exact=True).fill(
                "请平放在干燥的文件夹里。"
            )
            article.get_by_label("仅批准本条演练回复").check()
            if x["subject"] == "offline-A":
                article.locator("textarea").fill(
                    "请平放在干燥的文件夹里，避开水汽。"
                )
                expect(button(article, "提交模拟回复")).to_be_disabled()
                article.get_by_label("仅批准本条演练回复").check()
                page.set_viewport_size({"width": 920, "height": 980})
                article.locator("fieldset").filter(has_text="离线渠道演练").screenshot(
                    path=str(root / "narrow.png")
                )
            with page.expect_response(
                lambda r: r.url.endswith("/rehearsal") and r.request.method == "GET"
            ) as result:
                button(article, "提交模拟回复").click()
            data = result.value.json()
            assert data["reply"]["commentId"] == data["commentId"]
            expect(article).to_contain_text("已查回模拟回复")
            article.locator("fieldset").filter(has_text="离线渠道演练").screenshot(
                path=str(root / (x["platform"] + x["subject"] + ".png"))
            )
        x[action + "Read"] = data


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="run-", dir=os.getenv("CHANNEL_EVIDENCE_DIR")))
    print(root)
    (root / ".channel-rehearsal").touch()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        with server(root, "tests.channel_browser:fixture_app") as url:
            slots = json.loads((root / "slots.json").read_text())
            for slot, x in slots.items():
                print(slot, flush=True)
                page = browser.new_page(
                    timezone_id="UTC", viewport={"width": 1480, "height": 980}
                )
                page.route(
                    "**/*",
                    lambda route: route.continue_()
                    if route.request.url.startswith(url + "/")
                    else route.abort(),
                )
                page.set_default_timeout(4000)
                page.on("pageerror", lambda e: print("JS", e))
                page.on(
                    "response",
                    lambda r: print(r.status, r.url, r.text()[:220])
                    if r.status >= 400
                    else None,
                )
                try:
                    exercise(page, url, x)
                except Exception:
                    print(page.locator("body").inner_text()[-1100:])
                    raise
                finally:
                    (root / "results.json").write_text(
                        json.dumps(slots, ensure_ascii=False, indent=2)
                    )
                page.close()
        with server(root, "tests.channel_browser:fixture_app") as url:
            print("RESTART")
            for slot, x in slots.items():
                api = browser.new_page().request
                a = x["accountId"]
                assert api.post(url + f"/api/operating-accounts/{a}/select").ok
                base = url + "/api/creative-calendar"
                for action in ("draft", "submit"):
                    if action not in x:
                        continue
                    origin = x[action]
                    call = base + "/" + origin["scheduleId"]
                    resp = api.post(call + "/trigger")
                    assert (
                        resp.ok and resp.json()["operationId"] == origin["operationId"]
                    )
                    read = api.get(call + "/rehearsal").json()
                    assert (
                        read["submissions"] == 1
                        and read["receipt"] == x[action + "Read"]["receipt"]
                    )
                    reply = read["reply"]
                    assert reply is not None
                    body = {
                        k: reply[k] for k in ("text", "commentId", "approvedVersion")
                    }
                    assert (
                        api.post(call + "/rehearsal", data=body).json()["reply"]
                        == reply
                    )
                    assert (
                        api.post(
                            call + "/rehearsal", data={**body, "text": "修改未审批"}
                        ).status
                        == 409
                    )
                    x[action + "Restart"] = dict(
                        submissions=read["submissions"],
                        reply=reply,
                        receipt=read["receipt"],
                        editedRejected=409,
                    )
                if x["platform"] != "toutiao":
                    unsupported = "submit" if x["platform"] == "wechat-oa" else "draft"
                    fields = {
                        k: origin[k]
                        for k in (
                            "dueAt",
                            "onTimeUntil",
                            "expiresAt",
                            "workId",
                            "versionId",
                            "reviewId",
                            "generation",
                        )
                    }
                    rejected = api.post(
                        base,
                        data={
                            **fields,
                            "intentId": str(uuid4()),
                            "action": unsupported,
                        },
                    )
                    assert rejected.status == 422 and "不支持" in rejected.text(), (
                        rejected.text()
                    )
                    x["unsupported"] = rejected.json()
                if slot == "A":
                    foreign = base + "/" + slots["B"]["submit"]["scheduleId"]
                    assert api.get(foreign + "/rehearsal").status == 403
                    x["foreignAccount"] = 403
                grants = root / "operations" / "authorized-bindings.json"
                original = grants.read_text()
                updated = json.loads(original)
                updated["invalid-fixture-" + slot]["expires"] = time.time() - 30
                grants.write_text(json.dumps(updated))
                denied = api.get(call + "/rehearsal")
                assert denied.status in (409, 403), denied.text()
                x["expired"] = denied.json()
                grants.write_text(original)
                (root / "results.json").write_text(
                    json.dumps(slots, ensure_ascii=False, indent=2)
                )
            print("PASS", len(slots))
