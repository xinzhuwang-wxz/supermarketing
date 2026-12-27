"""Run after the frontend build. Real library, no model or public network."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright

from tests.channel_browser import server


def exercise(page, url, root):
    posts = []
    messages = []
    outputs = root / "outputs"
    for name in ("A", "B", "C"):
        file = outputs / name / "same.txt"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"访谈 {name}，请核对负责人。")
    Image.new("RGB", (40, 20), "purple").save(outputs / "B" / "other.png")

    def route(r):
        path = urlsplit(r.request.url).path
        if not r.request.url.startswith(url + "/"):
            return r.abort()
        if path == "/api/status":
            return r.fulfill(json=dict(gateway=True, transport="tool-fixture", runtime="dsh", personas=[]))
        if path == "/api/settings/bootstrap":
            return r.fulfill(json=dict(modelConfigured=True, runtime="dsh", gatewayUp=True))
        if path.startswith("/api/trends"):
            return r.abort()
        if r.request.method == "POST" and path == "/api/media-tasks/production":
            posts.append(r.request.post_data_json)
            if len(posts) == 1:
                assert r.fetch().ok
                return r.abort()
            return r.continue_()
        if path == "/api/chat/stream" and r.request.method == "POST":
            messages.append(r.request.post_data_json)
            return r.fulfill(content_type="text/event-stream", body='event: token\ndata: "已接收素材"\n\nevent: done\ndata: {}\n\n')
        if r.request.method != "GET":
            return r.abort()
        return r.continue_()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def open_batch():
        page.locator(".skill-card-name").get_by_text("批量处理", exact=True).click()

    page.route("**/*", route)
    page.goto(url + "/#/skills", wait_until="domcontentloaded")
    page.locator(".skill-card-name").get_by_text("选题矩阵", exact=True).click()
    prompt = page.get_by_label("任务内容", exact=True)
    reference = "仅参考 skills/builtin/skill-article-outline/SKILL.md 的方法，仍按主技能交付。"
    typed = '保留接收方手改\n{"操作":"示例"}\n' + reference
    prompt.fill(typed)
    expect(prompt).to_have_value(typed)
    page.get_by_text("参考其他方法或转交材料", exact=True).click()
    target = page.get_by_label("选择其他技能")
    target.select_option("skill-article-outline")
    button("仅参考方法").click()
    expect(prompt).to_have_value(typed)
    expect(page.get_by_text("参考方法 · 长文大纲")).to_be_visible()
    button("查看完整任务").click()
    expect(prompt).to_have_value(typed)
    expect(page.get_by_text("只借鉴这项技能", exact=False)).to_be_visible()
    button("移除参考方法 · 长文大纲").click()
    expect(prompt).to_have_value(typed)
    prompt.fill("保留接收方手改")
    button("仅参考方法").click()
    page.locator("dialog").get_by_role("button", name="关闭", exact=True).click()
    open_batch()
    button("读取内容库原件").click()
    choose = page.get_by_label("选择原件", exact=True)
    for path in ["A/same.txt", "B/same.txt", "B/other.png", "C/same.txt"]:
        choose.select_option(path)
        button("加入清单").click()
    (outputs / "C/same.txt").write_text("访谈 C 已更正")
    button("按清单处理 4 件").click()
    expect(button("查回原操作").first).to_be_enabled()
    expect(page.get_by_text("已收件 1 / 4", exact=True)).to_be_visible()
    page.reload(wait_until="domcontentloaded")
    open_batch()
    button("查回原操作").click()
    expect(page.get_by_text("已收件 2 / 4", exact=True)).to_be_visible()
    assert len(posts) == 2
    expect(page.get_by_text("类型不符或超过", exact=False)).to_be_visible()
    expect(page.get_by_text("原件版本已变化", exact=False)).to_be_visible()
    button("读取内容库原件").click()
    choose.select_option("C/same.txt")
    button("用所选原件补此项").last.click()
    button("仅处理此件").last.click()
    expect(page.get_by_text("已收件 3 / 4", exact=True)).to_be_visible()
    assert [job["path"] for job in posts] == ["A/same.txt", "B/same.txt", "C/same.txt"]
    files = list(outputs.glob("续作-*/*.txt"))
    assert len(files) == 3
    assert {f.read_text().strip() for f in files} == {"访谈 A，请核对负责人。", "访谈 B，请核对负责人。", "访谈 C 已更正"}
    target.select_option("audio-denoise")
    expect(page.get_by_text("接收方需要其他类型", exact=False)).to_be_visible()
    expect(button("核对并转交此件").first).to_be_disabled()
    target.select_option("ai-image-gen")
    expect(button("核对并转交此件").first).to_be_disabled()
    target.select_option("skill-content-matrix")
    rejected = outputs / ("续作-" + posts[1]["commandId"].replace("-", ""))
    next(rejected.glob("*.txt")).write_text("外部改写的内容")
    button("核对并转交此件").nth(1).click()
    expect(page.locator("section[aria-label=本机批处理] [role=alert]")).to_be_visible()
    expect(page.get_by_text("已收件 2 / 4", exact=True)).to_be_visible()
    assert len(posts) == 3
    button("核对并转交此件").first.click()
    expect(page.locator("#skill-title")).to_have_text("选题矩阵")
    materials = page.get_by_label("随任务提交的材料")
    expect(materials).to_contain_text("来自内容库「A」的「same.txt」")
    button("查看完整任务").click()
    expect(prompt).to_have_value("保留接收方手改")
    expect(materials).to_contain_text("使用前先核对接收文件")
    expect(materials).not_to_contain_text("SKILL.md")
    edited = "为社区读者整理三组选题，保留访谈原话。"
    prompt.fill(edited)
    page.locator("dialog").get_by_role("button", name="关闭", exact=True).click()
    open_batch()
    target.select_option("skill-content-matrix")
    button("核对并转交此件").last.click()
    expect(materials).to_contain_text("来自内容库「C」")
    expect(materials).to_contain_text("来自内容库「A」")
    expect(prompt).to_have_value(edited)
    materials.get_by_role("button", name="移除接收文件", exact=False).last.click()
    expect(materials).not_to_contain_text("来自内容库「C」")
    page.reload(wait_until="domcontentloaded")
    page.locator(".skill-card-name").get_by_text("选题矩阵", exact=True).click()
    expect(prompt).to_have_value(edited)
    button("查看完整任务").click()
    expect(materials).to_contain_text("来自内容库「A」")
    expect(materials).to_contain_text("参考方法 · 长文大纲")
    operation = posts[0]["commandId"].replace("-", "")
    expect(materials).not_to_contain_text(operation)
    button("去对话添加素材").click()
    chat = page.get_by_label("发消息", exact=True)
    expect(chat).to_have_value(edited)
    expect(materials).to_contain_text("来自内容库「A」")
    revision = edited + "补充建议标题。"
    chat.fill("")
    page.reload(wait_until="domcontentloaded")
    expect(chat).to_have_value("")
    expect(materials).to_contain_text("来自内容库「A」")
    expect(page.locator("body")).not_to_contain_text("skills/builtin/")
    chat.fill(revision)
    page.reload(wait_until="domcontentloaded")
    expect(chat).to_have_value(revision)
    expect(materials).to_contain_text("参考方法 · 长文大纲")
    button("发送").click()
    bubble = page.locator(".message-bubble.user")
    expect(bubble).to_contain_text(revision)
    expect(bubble).to_contain_text("来自内容库「A」")
    expect(bubble).not_to_contain_text("SKILL.md")
    expect(bubble).not_to_contain_text(operation)
    expect(page.get_by_text("已接收素材", exact=True).first).to_be_visible()
    assert len(posts) == 3 and len(messages) == 1
    body = messages[0]["message"]
    assert body.startswith("请执行 /skill-content-matrix。\n\n" + revision + "\n" + reference)
    assert "B/same.txt" not in body and "C/same.txt" not in body
    data = json.loads(body.splitlines()[-1])
    assert data["操作"] == operation and data["批次总数"] == 4
    assert data["原件"]["path"] == "A/same.txt"
    assert data["接收件"]["path"].startswith("续作-" + operation + "/")
    for key in ("原件", "接收件"):
        assert data[key]["sha256"] == sha256((outputs / data[key]["path"]).read_bytes()).hexdigest()
    page.reload(wait_until="domcontentloaded")
    expect(bubble).to_contain_text(revision)
    expect(bubble).to_contain_text("参考方法 · 长文大纲")
    expect(bubble).to_contain_text("来自内容库「A」")
    expect(bubble).not_to_contain_text("sha256")
    assert len(messages) == 1
    page.goto(url + "/#/skills", wait_until="domcontentloaded")
    page.locator(".skill-card-name").get_by_text("竞品分析", exact=True).click()
    before = "先比较两个栏目"
    prompt.fill(before)
    page.get_by_text("参考其他方法或转交材料", exact=True).click()
    target.select_option("skill-publish-checklist")
    button("仅参考方法").click()
    page.locator("dialog").get_by_role("button", name="关闭", exact=True).click()
    page.locator(".skill-card-name").get_by_text("选题矩阵", exact=True).click()
    page.get_by_text("参考其他方法或转交材料", exact=True).click()
    target.select_option("skill-competitor-analysis")
    button("转交任务草稿").click()
    expect(page.locator("#skill-title")).to_have_text("竞品分析")
    expect(prompt).to_have_value(before + "\n\n" + edited)
    expect(materials).to_contain_text("参考方法 · 发布前检查")
    expect(materials).to_contain_text("参考方法 · 长文大纲")
    expect(materials).to_contain_text("来自内容库「A」")
    button("开始处理").click()
    expect(bubble).to_contain_text(before)
    expect(bubble).to_contain_text(edited)
    expect(bubble).to_contain_text("参考方法 · 发布前检查")
    expect(bubble).not_to_contain_text(operation)
    expect(page.get_by_text("已接收素材", exact=True).first).to_be_visible()
    assert len(messages) == 2 and len(posts) == 3
    forwarded = messages[-1]["message"]
    assert forwarded.startswith("请执行 /skill-competitor-analysis，内容如下：\n\n" + before + "\n\n" + edited)
    assert reference in forwarded and "skills/builtin/skill-publish-checklist/SKILL.md" in forwarded
    assert json.loads(forwarded.splitlines()[-1]) == data
    print("原操作查回、补件、转交、对话手改、历史恢复与跨技能转交通过", flush=True)
    page.unroute_all(behavior="wait")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, server(Path(tmp)) as base, sync_playwright() as pw:
        exercise(pw.chromium.launch().new_page(), base, Path(tmp))
