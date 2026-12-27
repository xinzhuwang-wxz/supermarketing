"""Run on a built, isolated marketing copy with Chrome and synthetic data only."""

import os
import socket
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4

import uvicorn
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright

APP = Path(__file__).resolve().parents[1]
URL = "https://example.org/guide?section=books&day=6"
BODY = "## 第一天，从书架到街角\n\n周六上午九点，在图书馆门口集合。我们从一张地图开始，循着小巷走过六家老书店。"
BODY += "".join(f"\n\n第{i}站，读者沿河散步。午后的阳光落在靠窗的书桌上，志愿者将讲述这座小城的故事。" for i in range(1, 38))
BODY += "\n\n> 寻找旧书相遇的地方。\n\n[预约地点](https://example.org/place)\n\n---\n\n查看原文 · " + URL


def seed(web, outputs):
    from easel.generation_contract import freeze_contract
    from web import manuscript_generation

    assert web.OUTPUTS_DIR.resolve() == outputs.resolve()
    origin = "http://localhost:7860"
    api = TestClient(web.app, base_url=origin, headers={"Origin": origin})
    media = ["reading/cover.png", "reading/content.png"]
    (outputs / "reading").mkdir(parents=True, exist_ok=True)
    cover = Image.new("RGB", (900, 380), "#ffd49e")
    draw = ImageDraw.Draw(cover)
    draw.ellipse((530, 44, 730, 244), fill="#e86847")
    for x, y, color in [(260, 182, "#609d91"), (680, 214, "#19585c"), (0, 274, "#284455")]:
        draw.ellipse((x-430, y, x+430, y+390), fill=color)
    cover.save(outputs / media[0])
    photo = Image.new("RGB", (640, 300), "#edebde")
    draw = ImageDraw.Draw(photo)
    for i, h in enumerate((128, 196, 228, 154, 186, 104)):
        draw.rectangle((60+i*90, 270-h, 128+i*90, 270), fill=("#29546c", "#538e89")[i % 2])
    photo.save(outputs / media[1])
    source = dict(sourceId=uuid4().hex, title="城南读书会 · 沿河寻访老书店", body="周六读书会的原始记录。", media=media)
    key = api.post("/api/manuscripts", json=source).raise_for_status().json()["id"]
    draft = dict(platform="wechat-oa", title=source["title"], body=BODY, format="article", media=media,
                 placements={media[1]: 2}, captions={media[1]: "六家书店的活动名额"})
    path = f"/api/manuscripts/{key}/variants"
    vid = api.put(path, json=draft).raise_for_status().json()["variants"][0]["id"]
    for revision in (1, 2):
        api.put(path, json=dict(draft, id=vid, revision=revision, summary=f"第{revision}次导览")).raise_for_status()
    old = api.post("/api/manuscripts", json=dict(sourceId=uuid4().hex, title="旧稿", body="初次访谈。")).raise_for_status().json()
    check = api.post("/api/manuscripts", json=dict(source, sourceId=uuid4().hex, title="待核对导览人数")).raise_for_status().json()
    uid = check["id"]
    row_id = api.put(f"/api/manuscripts/{uid}/variants", json=draft).raise_for_status().json()["variants"][0]["id"]
    with web.manuscripts.Manuscripts(outputs).edit(uid) as item:
        row = item["variants"][0]
        row["generationContract"] = freeze_contract(
            platform="wechat-oa", requirements=[dict(kind="review", value="逐项核对各家书店的导览人数")])
        manuscript_generation.reset(item, row, outputs)
    return f"#/manuscripts/{key}/{vid}", "#/manuscripts/" + old["id"], f"#/manuscripts/{uid}/{row_id}"


def exercise(page, base, links, dest):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    opened = []

    def local_only(route):
        if route.request.url.startswith(base):
            route.continue_()
        elif route.request.url == URL:
            opened.append(route.request.headers.get("referer"))
            route.fulfill(status=200, body="local fixture")
        else:
            route.abort()

    page.context.route("**/*", local_only)
    page.set_default_timeout(5000)
    loc = page.locator
    article = loc(".ms-preview > article")
    tools = loc(".ms-tools")
    body = loc(".ms-body")
    def button(name):
        return tools.get_by_role("button", name=name, exact=True)

    def shot(name):
        for sel in (".ms-studio", ".ms-panel", ".ms-tools", ".ms-preview"):
            assert loc(sel).evaluate("e=>e.scrollWidth<=e.clientWidth+1"), sel
        page.screenshot(path=f"{dest}-{name}.png")

    page.goto(base + links[1])
    expect(body).to_be_visible()
    expect(body).to_have_value("初次访谈。")
    shot("old")
    page.goto(base + links[0])
    expect(article).to_be_visible()
    expect(article.locator("header h3 textarea")).to_have_value("城南读书会 · 沿河寻访老书店")
    expect(article.locator("h2")).to_have_text("第一天，从书架到街角")
    expect(button("文本模式")).to_be_enabled()
    expect(loc(".mlp-context")).to_contain_text("发布目标 · 未选择")
    expect(loc(".ms-save-state")).to_contain_text("版本 3")
    expect(article.locator('[data-paragraph="2"] + figure figcaption textarea')).to_have_value("六家书店的活动名额")
    page.wait_for_function("()=>[...document.querySelectorAll('.ms-preview > article img')].every(i=>i.naturalWidth)")
    shot("start")
    anchor = article.get_by_role("link", name="查看原文 · example.org")
    expect(anchor).to_have_attribute("href", URL)
    expect(anchor).to_have_attribute("rel", "noopener noreferrer")
    expect(anchor).to_have_attribute("target", "_blank")
    anchor.scroll_into_view_if_needed()
    shot("link")
    with page.expect_popup() as popup:
        anchor.click()
    popup.value.wait_for_load_state()
    assert opened == [None] and popup.value.evaluate("window.opener === null")
    popup.value.close()
    para = article.locator('[data-paragraph="18"]')
    para.evaluate("e=>e.scrollIntoView({block:'start'})")
    loc(".ms-preview > .mlp-nav").get_by_text("对照原稿").click()
    expect(article).to_contain_text("周六读书会的原始记录")
    loc(".ms-preview > .mlp-nav").get_by_text("看目标版本").click()
    expect(para).to_be_in_viewport()
    button("文本模式").click()
    expect(body).to_be_focused()
    expect(body).to_have_value(BODY)
    offset = body.evaluate("e=>e.selectionStart")
    assert BODY[offset:].startswith("第16站"), BODY[offset:offset+30]
    shot("edit")
    page.reload()
    button("审校").click()
    expect(loc(".ms-handoff > h3")).to_be_focused()
    expect(loc(".ms-handoff > h3")).to_be_in_viewport()
    shot("review")
    button("预览").click()
    expect(article).to_be_visible()
    if loc(".mlp-return").is_visible():
        loc(".mlp-return").click()
    else:
        loc(".ms-preview-switch").click()
    expect(loc(".ms-handoff > h3")).to_be_in_viewport()
    page.reload()
    button("属性").click()
    expect(loc(".ms-inspector")).to_be_focused()
    expect(loc(".ms-inspector-head")).to_be_in_viewport()
    body.fill("手改内容。\n\n" + BODY)
    page.reload()
    expect(body).to_be_visible()
    expect(body).to_have_value("手改内容。\n\n" + BODY)
    expect(loc(".ms-save-state")).to_contain_text("未保存")
    shot("dirty")
    button("保存平台稿").click()
    expect(loc(".ms-save-state")).to_contain_text("版本 4")
    page.reload()
    expect(article.locator('[data-paragraph="1"] textarea')).to_have_value("手改内容。")
    expect(article.locator('[data-paragraph="3"] + figure figcaption textarea')).to_have_value("六家书店的活动名额")
    expect(body).to_have_value("手改内容。\n\n" + BODY)
    shot("saved")
    current = "手改内容。\n\n" + BODY
    nav = loc(".ms-preview > .mlp-nav")
    undo = button("撤销操作")
    def drag(label):
        return article.get_by_role("button", name="拖动" + label, exact=True)
    def para_text(n):
        return article.locator(f'[data-paragraph="{n}"] textarea')
    nav.get_by_text("发布预览", exact=True).click()
    expect(article.locator("header h3")).to_have_text("城南读书会 · 沿河寻访老书店")
    expect(article.locator("textarea")).to_have_count(0)
    expect(article.locator("figcaption")).to_have_text("六家书店的活动名额")
    nav.get_by_text("编辑文档", exact=True).click()
    article.locator("header h3 textarea").fill("城南读书会 · 沿河探访")
    article.locator("blockquote").click()
    quote = article.locator('[data-style="quote"] textarea')
    expect(quote).to_have_value("寻找旧书相遇的地方。")
    quote.fill("寻找新朋友。")
    quote.press("Escape")
    expect(article.locator("blockquote")).to_have_text("寻找新朋友。")
    current = current.replace("寻找旧书相遇的地方。", "寻找新朋友。")
    expect(body).to_have_value(current)
    article.get_by_text("编辑链接文字", exact=True).click()
    label = article.locator('[data-style="link"] textarea')
    label.fill("集合地点")
    label.press("Escape")
    current = current.replace("[预约地点]", "[集合地点]")
    expect(body).to_have_value(current)
    expect(article.get_by_role("link", name="集合地点")).to_have_attribute("href", "https://example.org/place")
    article.locator("h2").click()
    expect(para_text(2)).to_have_value("第一天，从书架到街角")
    para_text(2).fill("周末的阅读路线")
    para_text(2).press("Escape")
    expect(article.locator("h2")).to_have_text("周末的阅读路线")
    current = current.replace("第一天，从书架到街角", "周末的阅读路线")
    expect(body).to_have_value(current)
    para_text(3).fill("上午九点在图书馆门口见。")
    current = current.replace(BODY.split("\n\n")[1], "上午九点在图书馆门口见。")
    expect(body).to_have_value(current)
    drag("第 3 段").click()
    shot("menu")
    article.get_by_text("下移一格", exact=True).click()
    expect(article.locator('[data-paragraph="4"] + figure')).to_be_visible()
    expect(drag("第 4 段")).to_be_focused()
    expect(para_text(4)).to_have_value("上午九点在图书馆门口见。")
    undo.click()
    expect(body).to_have_value(current)
    expect(article.locator('[data-paragraph="3"] + figure')).to_be_visible()
    drag("正文图 1").press("ArrowUp")
    expect(article.locator('[data-paragraph="2"] + figure')).to_be_visible()
    expect(drag("正文图 1")).to_be_focused()
    undo.click()
    expect(article.locator('[data-paragraph="3"] + figure')).to_be_visible()
    if page.viewport_size["width"] == 1440:
        drag("第 3 段").drag_to(article.locator('[data-paragraph="1"]'), target_position={"x": 45, "y": 3})
    else:
        drag("第 3 段").click()
        article.get_by_text("上移一格", exact=True).click()
        drag("第 2 段").click()
        article.get_by_text("上移一格", exact=True).click()
    expect(para_text(1)).to_have_value("上午九点在图书馆门口见。")
    expect(article.locator('[data-paragraph="1"] + figure')).to_be_visible()
    if page.viewport_size["width"] == 1440:
        expect(drag("第 1 段")).to_be_focused()
        drag("正文图 1").evaluate("e=>e.scrollIntoView({block:'start'})")
        expect(drag("正文图 1")).to_be_in_viewport()
        expect(article.locator('[data-paragraph="3"]')).to_be_in_viewport()
        handle = drag("正文图 1").bounding_box()
        heading = article.locator('[data-paragraph="3"]').bounding_box()
        page.mouse.move(handle["x"] + 12, handle["y"] + 12)
        page.mouse.down()
        page.mouse.move(heading["x"] + 70, heading["y"] + 4, steps=15)
        page.mouse.move(heading["x"] + 72, heading["y"] + 4)
        page.mouse.up()
    else:
        drag("正文图 1").click()
        article.get_by_text("下移一格", exact=True).click()
    expect(article.locator('[data-paragraph="2"] + figure')).to_be_visible()
    texts = current.split("\n\n")
    current = "\n\n".join([texts[2], texts[0], texts[1], *texts[3:]])
    expect(body).to_have_value(current)
    nav.get_by_text("对照原稿", exact=True).click()
    expect(article.locator("textarea")).to_have_count(0)
    expect(article).to_contain_text("周六读书会的原始记录")
    nav.get_by_text("看目标版本", exact=True).click()
    expect(para_text(1)).to_have_value("上午九点在图书馆门口见。")
    page.reload()
    expect(body).to_have_value(current)
    expect(para_text(1)).to_have_value("上午九点在图书馆门口见。")
    expect(article.locator('[data-paragraph="2"] + figure')).to_be_visible()
    shot("document")
    button("保存平台稿").click()
    expect(loc(".ms-save-state")).to_contain_text("版本 5")
    page.reload()
    expect(body).to_have_value(current)
    expect(article.locator('[data-paragraph="2"] + figure figcaption textarea')).to_have_value("六家书店的活动名额")
    expect(article.locator("header h3 textarea")).to_have_value("城南读书会 · 沿河探访")
    expect(article.get_by_role("link", name="集合地点")).to_have_attribute("href", "https://example.org/place")
    shot("moved")
    drag("第 3 段").click()
    with page.expect_file_chooser() as chooser:
        article.get_by_text("下方插入图片", exact=True).click()
    chooser.value.set_files(str(dest.parent / "insert.png"))
    expect(article.locator("figure")).to_have_count(2)
    expect(article.locator('[data-paragraph="3"] + figure')).to_be_visible()
    old_src = article.locator("figure img").last.get_attribute("src")
    with page.expect_file_chooser() as chooser:
        article.locator("figure").last.get_by_text("替换图片", exact=True).click()
    chooser.value.set_files(str(dest.parent / "replace.png"))
    expect(article.locator("figure img").last).not_to_have_attribute("src", old_src)
    expect(article.locator("figure")).to_have_count(2)
    expect(body).to_have_value(current)
    undo.click()
    expect(article.locator("figure img").last).to_have_attribute("src", old_src)
    undo.click()
    expect(article.locator("figure")).to_have_count(1)
    expect(body).to_have_value(current)
    page.goto(base + links[2])
    expect(article).to_be_visible()
    expect(button("文本模式")).to_be_enabled()
    button("审校").click()
    panel = loc(".ms-inspector > .requirements-check").last
    expect(panel.locator(":scope > summary")).to_be_focused()
    expect(panel.locator(".req-review")).to_be_visible()
    expect(panel.locator(":scope > summary")).to_be_in_viewport()
    actor = panel.locator('[data-field="actor"]')
    actor.fill("本机审校")
    shot("checks")
    button("预览").click()
    expect(article).to_be_visible()
    if loc(".mlp-return").is_visible():
        loc(".mlp-return").click()
    else:
        loc(".ms-preview-switch").click()
    expect(actor).to_have_value("本机审校")
    expect(actor).to_be_in_viewport()
    page.goto(base + links[2] + "?focus=review")
    page.reload()
    expect(panel.locator(":scope > summary")).to_be_in_viewport()
    expect(panel.locator(".req-review")).to_be_visible()
    shot("focus")
    page.goto(base + links[0])
    expect(article).to_be_visible()
    if page.viewport_size["width"] == 390:
        button("稿库").click()
    old = loc(".ms-list").get_by_role("button", name="旧稿").first
    old.click()
    expect(body).to_have_value("初次访谈。")
    assert not errors, errors


def check_readback(web, page, base, dest):
    api = TestClient(web.app, base_url="http://localhost:7860", headers={"Origin": "http://localhost:7860"})
    media = ["reading/cover.png", "reading/content.png"]
    loc = page.locator
    article = loc(".ms-preview > article")
    tools = loc(".ms-tools")
    changes = []
    page.on("request", lambda r: changes.append(r.url) if r.method != "GET" and "/variants/" in r.url else None)
    for stage, label in [("review", "已审核"), ("schedule", "已排期"), ("handoff", "已交接"),
                         ("record", "已登记发布"), ("lock", "已审核")]:
        title = f"{page.viewport_size['width']} 人读书会 · {label}" + (" · 锁定" if stage == "lock" else "")
        source = dict(sourceId=uuid4().hex, title=title, body="周六活动原始记录。", media=media)
        key = api.post("/api/manuscripts", json=source).raise_for_status().json()["id"]
        draft = dict(platform="wechat-oa", title=title, body=BODY, format="article", media=media,
                     placements={media[1]: 2}, captions={media[1]: "各站名额"}, summary="周六的书店漫步计划。")
        path = f"/api/manuscripts/{key}/variants"
        vid = api.put(path, json=draft).raise_for_status().json()["variants"][0]["id"]
        url = path + "/" + vid
        api.post(url + "/review", json=dict(confirmed=True, revision=1)).raise_for_status()
        if stage == "lock":
            api.post(url + "/edits", json=dict(action="lock", locked=True, baseRevision=2, requestId="hold")).raise_for_status()
        elif stage != "review":
            params = dict(confirmed=True, revision=2)
            if stage == "schedule":
                params.update(date="2030-06-18", time="13:00")
            if stage == "record":
                params.update(date="2026-06-18", url="https://mp.weixin.qq.com/s/local-fixture-" + key)
            result = api.post(url + "/" + stage, json=params)
            assert result.is_success, result.text
        link = base + f"#/manuscripts/{key}/{vid}"
        page.goto(link)
        page.reload()
        expect(loc(".ms-record")).to_be_visible()
        expect(loc(".ms-save-state")).to_contain_text(label)
        expect(article.locator("h2")).to_have_text("第一天，从书架到街角")
        expect(article.locator('figure figcaption')).to_have_text("各站名额")
        expect(article.locator("textarea")).to_have_count(0)
        expect(loc("[data-save-variant]")).to_have_count(0)
        if stage in ("record", "lock"):
            expect(loc(".ms-save-state")).to_contain_text("只读")
            expect(tools.get_by_text("改稿", exact=True)).to_have_count(0)
        else:
            expect(tools.get_by_text("改稿", exact=True)).to_be_enabled()
        if stage == "schedule":
            expect(loc(".ms-record")).to_contain_text("2030-06-18 13:00")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=f"{dest}-{stage}.png")
        loc(".ms-record summary").filter(has_text="版本回看").click()
        expect(loc(".ms-versions-reader")).to_contain_text("第一天，从书架到街角")
        loc(".ms-record summary").filter(has_text="版本回看").click()
        loc(".ms-preview > .mlp-nav").get_by_text("对照原稿").click()
        expect(article).to_contain_text("周六活动原始记录。")
        if stage == "review":
            review = link
            review_path = path
            page.goto(link + "?focus=body-images")
            page.reload()
            expect(loc(".ms-media > summary")).to_be_focused()
    if page.viewport_size["width"] == 390:
        tools.get_by_text("稿库", exact=True).click()
    loc(".ms-list").get_by_role("button", name=f"{page.viewport_size['width']} 人读书会 · 已审核").last.click()
    expect(page).to_have_url(review)
    expect(loc(".ms-record")).to_be_visible()
    assert not changes, changes
    tools.get_by_text("改稿", exact=True).click()
    field = article.locator('[data-paragraph="2"] textarea')
    field.fill("保留本地手改，复审后再交付。")
    page.reload()
    expect(field).to_have_value("保留本地手改，复审后再交付。")
    expect(loc(".ms-save-state")).to_contain_text("未保存")
    page.screenshot(path=f"{dest}-revise.png")
    tools.get_by_text("保存平台稿").click()
    expect(loc(".ms-save-state")).to_contain_text("版本 3")
    row = api.get(review_path.rsplit("/", 1)[0]).raise_for_status().json()["variants"][0]
    assert row["status"] == "draft" and "保留本地手改" in row["body"]


def main():
    evidence = Path(sys.argv[1]).resolve()
    evidence.mkdir(exist_ok=False)
    Image.new("RGB", (580, 270), "#275443").save(evidence / "insert.png")
    Image.new("RGB", (600, 280), "#cf7143").save(evidence / "replace.png")
    assert not (APP / ".env").exists()
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        outputs = Path(tmp) / "outputs"
        os.environ.update(EASEL_PORT=str(port), EASEL_ROOT=str(APP), SUPERMARKETING_OUTPUTS_DIR=str(outputs),
                          SUPERMARKETING_RUNTIME_DIR=tmp + "/runtime", SUPERMARKETING_OPERATIONS_DIR=tmp + "/operations")
        sys.path.insert(0, str(APP))
        from web import app as web

        links = seed(web, outputs)
        server = uvicorn.Server(uvicorn.Config(web.app, lifespan="off", log_level="warning"))
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                for width in (390, 1440):
                    page = browser.new_page(viewport=dict(width=width, height=844), color_scheme="dark" if width == 1440 else "light")
                    try:
                        if width == 1440:
                            links = seed(web, outputs)
                        exercise(page, f"http://127.0.0.1:{port}/", links, evidence / str(width))
                        check_readback(web, page, f"http://127.0.0.1:{port}/", evidence / str(width))
                        print(width, "passed", flush=True)
                    except Exception:
                        page.screenshot(path=evidence / f"{width}-failed.png")
                        raise
                    finally:
                        page.close()
        finally:
            server.should_exit = True
            worker.join(timeout=10)


if __name__ == "__main__":
    main()
