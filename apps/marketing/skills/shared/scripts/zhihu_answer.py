#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""zhihu_answer.py — 用已登录的 ZhihuProfile 对知乎问题发布回答。

用法（CWD=项目根）：
  # 预览（dry-run，不真正发布）：
  python skills/shared/scripts/zhihu_answer.py \
      --question https://www.zhihu.com/question/XXXXX \
      --content-file outputs/zhihu_answers/story1.md

  # 真正发布：
  python skills/shared/scripts/zhihu_answer.py \
      --question https://www.zhihu.com/question/XXXXX \
      --content-file outputs/zhihu_answers/story1.md \
      --exec

  # 有头模式（调试/首次校准）：
  python skills/shared/scripts/zhihu_answer.py \
      --question https://www.zhihu.com/question/XXXXX \
      --content-file outputs/zhihu_answers/story1.md \
      --exec --headed

依赖：playwright + chromium（与 web_publisher 共用 ZhihuProfile）
"""

from __future__ import annotations
import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content_guard  # noqa: E402  出站内容安全闸门

# PROJECT_ROOT：优先 EASEL_ROOT env（gateway/CLI/web 注入），否则按 __file__ 上溯。
# ⚠️ 本脚本会被 sync.sh 拍平复制到 workspace/shared/scripts/，那里 parents[3] 会算错根，
# 相对 content-file 会解析到错误目录——故 env 兜底不可省（与 manifest.py 同款）。
PROJECT_ROOT = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[3])
PROFILE_DIR = Path.home() / ".easel-browser-profiles" / "ZhihuProfile"

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
    "--disable-extensions", "--disable-background-networking",
    "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
    "--mute-audio", "--no-first-run", "--no-default-browser-check",
]

EDITOR_CHECK = ".public-DraftEditor-content, .DraftEditor-editorContainer [contenteditable=true]"
EFFECT_KIND = "zhihu-answer"


def die(msg: str, code: int = 1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _effects():
    if (PROJECT_ROOT / "easel" / "skill_effects.py").is_file() and str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    try:
        from easel import skill_effects
    except ImportError:
        die("找不到 SuperMarketing 操作记录模块。请从产品工作区运行。")
    return skill_effects


def _question_path(url: str):
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.netloc.lower() not in ("zhihu.com", "www.zhihu.com"):
        return None
    return re.fullmatch(r"/question/([0-9]+)(?:/answer/([0-9]+))?/?", parts.path)


def _existing_answer(buttons) -> bool:
    labels = {"编辑回答", "修改回答", "提交修改", "继续写回答", "继续编辑", "编辑草稿", "查看我的回答"}
    return any(button.is_visible() and button.inner_text().strip() in labels for button in buttons)


def _click_write_answer_btn(page) -> bool:
    """Only open a new answer. Never fall back to editing the existing answer."""
    try:
        if _existing_answer(page.query_selector_all("button, [role=button], a")):
            print("[WARN] 已有回答或草稿，保留原件，请到知乎核对。", file=sys.stderr)
            return False
        button = page.locator("button.WriteAnswerButton:text-is('写回答')").first
        button.wait_for(state="visible", timeout=8000)
        if button.inner_text().strip() != "写回答" or not button.is_enabled():
            print("[WARN] 未确认新回答入口，保留原件。", file=sys.stderr)
            return False
        button.click(timeout=5000)
        page.wait_for_timeout(3000)
        return not _existing_answer(page.query_selector_all("button, [role=button], a"))
    except Exception:
        print("[WARN] 无法确认写回答入口，未继续操作。", file=sys.stderr)
        return False


def _find_editor(page):
    """找到可见的回答编辑器元素。"""
    selectors = [
        ".DraftEditor-editorContainer [contenteditable=true]",
        ".public-DraftEditor-content",
        ".AnswerForm [contenteditable=true]",
    ]
    for sel in selectors:
        try:
            el = page.wait_for_selector(f"{sel}:visible", timeout=5000)
            if el:
                print(f"[INFO] 找到编辑器: {sel}", file=sys.stderr)
                return el
        except Exception:
            pass
    return None


def type_into_editor(page, text: str) -> bool:
    """Only type into a newly opened, empty answer editor."""
    if not _click_write_answer_btn(page):
        return False
    editor = _find_editor(page)
    if not editor:
        print("[ERROR] 未找到回答编辑器", file=sys.stderr)
        return False

    try:
        for focused in (False, True):
            if (editor.inner_text().strip("\r\n") or editor.query_selector(
                    "img, video, iframe, audio, [data-block-type=atomic], [contenteditable=false]")
                    or _existing_answer(page.query_selector_all("button, [role=button], a"))):
                print("[WARN] 已有回答或草稿，保留原件，未写入。", file=sys.stderr)
                return False
            if not focused:
                editor.click()
                page.wait_for_timeout(500)
    except Exception:
        print("[ERROR] 无法确认空白编辑器，未写入。", file=sys.stderr)
        return False

    # 软换行保留原文行数，避免 contenteditable 的段落节点产生额外空行。
    paragraphs = text.replace("\r\n", "\n").split('\n')
    for i, para in enumerate(paragraphs):
        if para:
            page.keyboard.type(para, delay=10)
        if i < len(paragraphs) - 1:
            page.keyboard.press("Shift+Enter")

    page.wait_for_timeout(1500)
    try:
        observed = editor.inner_text().replace("\r\n", "\n")
    except Exception as error:
        print(f"[ERROR] 无法核对编辑器内容：{error}", file=sys.stderr)
        return False
    if observed != text.replace("\r\n", "\n"):
        print("[ERROR] 编辑器内容与待发布文本不一致", file=sys.stderr)
        return False
    return True


def _click_publish_btn(page) -> bool:
    """Attempt one trusted click on a visible, enabled submission button."""
    buttons = page.query_selector_all("button")
    if _existing_answer(buttons):
        print("[WARN] 已有回答或修改入口，保留原件，未提交。", file=sys.stderr)
        return False
    for button in buttons:
        if not button.is_visible() or not button.is_enabled():
            continue
        label = button.inner_text().strip()
        if label != "发布回答":
            continue
        try:
            button.click(timeout=5000)
        except Exception:
            print("[WARN] 发布点击状态待核实，未重试", file=sys.stderr)
        page.wait_for_timeout(4000)
        return True
    print("[WARN] 未找到可用的发布回答按钮", file=sys.stderr)
    return False


def classify_publish_outcome(question_url: str, final_url: str) -> dict:
    """判定发布结果。只解析 URL 的路径部分，不做整串子串匹配。

    返回 {"outcome": ..., "success": bool, "detail": str}，其中
    outcome ∈ {"verified", "login_required", "unverified"}。

    - verified：落在同一问题 id 下的回答地址，且回答 id 不是输入地址里原有的。
    - login_required：发布后跳到登录页（可能未登录或登录态失效）。
    - unverified：仍在问题页或其他情况，需手动检查账号回答列表确认。
    """
    f_path = urlparse(final_url).path

    if re.search(r"(signin|login)", f_path, re.IGNORECASE):
        return {"outcome": "login_required", "success": False,
                "detail": "发布后跳到登录页，可能未登录或登录态失效"}

    m_q = _question_path(question_url)
    m_a = _question_path(final_url)
    qid = m_q.group(1) if m_q else None

    if m_a and m_a.group(2) and qid == m_a.group(1):
        # 输入地址本身可能是某个回答链接：回答 id 与输入一致则不是本次新发布
        if m_q.group(2) == m_a.group(2):
            return {"outcome": "unverified", "success": False,
                    "detail": "地址中的回答 id 与输入地址一致，非本次新发布"}
        return {"outcome": "verified", "success": True,
                "detail": f"新回答地址 /question/{qid}/answer/{m_a.group(2)}"}

    return {"outcome": "unverified", "success": False,
            "detail": "发布后未落到新回答地址，请手动检查账号回答列表确认"}


def _subject(context):
    """Require the exact authenticated identity response, never a nickname or browser path."""
    from zhihu_comments_fetch import ACCOUNT_URL

    try:
        response = context.request.get(ACCOUNT_URL, timeout=3000, max_redirects=0)
        if response.status != 200 or response.url != ACCOUNT_URL:
            return None
        user = response.json()
        if isinstance(user, dict) and "error" not in user and isinstance(user.get("id"), str):
            if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", user["id"]):
                return user["id"]
    except Exception:
        pass
    return None


def _matches_answer(page, answer_id, actor, content):
    # Correlate the browser destination with the answer's own author and text.
    return page.evaluate("""([id, author, text]) => {
        const clean = value => value.replace(/\\s+/g, '');
        const rows = Array.from(document.querySelectorAll('.AnswerItem[data-zop]')).filter(row => {
            try {
                const metadata = JSON.parse(row.getAttribute('data-zop'));
                const body = row.querySelector('.RichContent-inner .RichText');
                return String(metadata.itemId) === id && metadata.authorId === author &&
                    body && body.getClientRects().length && clean(body.innerText) === clean(text);
            } catch { return false; }
        });
        return rows.length === 1;
    }""", [answer_id, actor, content]) is True


def _execute_on_page(page, question_url, content, actor):
    target = _question_path(question_url)
    current = _question_path(page.url)
    if not actor or not target or not current or current[1] != target[1] or urlparse(page.url).scheme != "https":
        return {"success": False, "error": "无法确认登录账号与问题，未提交", "state": "blocked"}
    effects = _effects()
    # Earlier records cannot prove whose session issued the request. Preserve
    # them for explicit lookup and never convert them into a fresh submission.
    legacy = effects._store().find(EFFECT_KIND, "request:" + effects._fingerprint([target[1], content]))
    if legacy and legacy["state"] != "prepared":
        return {"success": False, "state": "unknown", "operation_id": legacy["operation_id"],
                "message": "旧记录缺少账号归属，请核对原操作，未重复提交。"}
    scope = effects._fingerprint(["zhihu", actor])

    def submit():
        try:
            if _subject(page.context) != actor or not type_into_editor(page, content):
                return None
            before = _question_path(page.url)
            if (not before or before[1] != target[1] or urlparse(page.url).scheme != "https"
                    or _subject(page.context) != actor or not _click_publish_btn(page)):
                return None
            final = page.url
            answer = _question_path(final)
            if (not answer or not classify_publish_outcome(question_url, final)["success"]
                    or answer.groups() == before.groups() or urlparse(final).scheme != "https"
                    or not _matches_answer(page, answer[2], actor, content)
                    or _subject(page.context) != actor):
                return None
            return {"success": True, "outcome": "verified", "error": "", "accountFingerprint": scope,
                    "url": f"https://www.zhihu.com/question/{answer[1]}/answer/{answer[2]}"}
        except Exception:
            return None

    if _subject(page.context) != actor:
        return {"success": False, "error": "登录身份已变化，未提交", "state": "blocked"}
    record = effects.execute(EFFECT_KIND, [scope, target[1], content], None, submit)
    info = {"operation_id": record["operation_id"], "state": record["state"]}
    if record["state"] in ("remote_succeeded", "success"):
        if record["receipt"].get("accountFingerprint") == scope and _subject(page.context) == actor:
            return {**record["receipt"], **info}
        info["state"] = "unknown"
    return {**info, "success": False, "url": "", "outcome": "unverified",
            "message": "请核对当前登录身份和原操作。相同账号、问题和正文不会重复发送。"}


def publish_answer(question_url: str, content: str, headed: bool = False, dry_run: bool = True,
                   expected_account_id: str | None = None) -> dict:
    from playwright.sync_api import sync_playwright

    target = _question_path(question_url)
    if not target:
        die("请提供知乎问题或回答的完整 URL。")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=not headed, args=LAUNCH_ARGS,
            viewport={"width": 1280, "height": 900},
        )
        try:
            page = ctx.new_page()
            page.goto(question_url, wait_until="networkidle", timeout=40000)
            page.wait_for_timeout(2000)
            if page.query_selector(".SignContainer, .Login-content"):
                return {"success": False, "error": "未登录知乎，请先在账号页核对登录"}
            actor = _subject(ctx)
            if expected_account_id is not None and actor != expected_account_id:
                return {"success": False, "state": "blocked", "error": "当前登录账号与确认账号不一致，未提交"}
            if dry_run:
                title = page.query_selector("h1.QuestionHeader-title, h1")
                print(f"[DRY-RUN] 将回答问题：{title.inner_text().strip()[:60] if title else target[1]}", file=sys.stderr)
                print(f"[DRY-RUN] 回答字数：{len(content)} 字", file=sys.stderr)
                return {"success": True, "dry_run": True, "url": question_url, "accountId": actor}
            return _execute_on_page(page, question_url, content, actor)
        finally:
            ctx.close()


def _selftest() -> int:
    """轻量自测（不启浏览器）：校验选择器常量、内容读取与相对路径解析逻辑。"""
    import tempfile
    assert EDITOR_CHECK and "contenteditable" in EDITOR_CHECK, "编辑器选择器不应为空"
    assert LAUNCH_ARGS and "--disable-blink-features=AutomationControlled" in LAUNCH_ARGS, "反检测参数缺失"
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "a.md"
        f.write_text("回答正文\n\n第二段", encoding="utf-8")
        assert f.read_text(encoding="utf-8").strip() == "回答正文\n\n第二段"
    # 相对 content-file 应挂到 PROJECT_ROOT 下
    rel = Path("outputs/x/answer.md")
    assert (PROJECT_ROOT / rel).is_absolute()
    # issue #113：发布结果判定（离线，不启浏览器）
    outcome_cases = [
        # (question_url, final_url, 期望 outcome, 期望 success)
        ("https://www.zhihu.com/question/12345",
         "https://www.zhihu.com/question/12345",
         "unverified", False),  # 仍在问题页：发布被拒/风控/验证
        ("https://www.zhihu.com/question/12345",
         "https://www.zhihu.com/question/12345/answer/67890",
         "verified", True),  # 新回答地址
        ("https://www.zhihu.com/question/12345",
         "https://www.zhihu.com/signin?next=%2Fquestion%2F12345",
         "login_required", False),  # 跳登录页（回跳参数含 question 也不能误判）
        ("https://www.zhihu.com/question/12345/answer/11111",
         "https://www.zhihu.com/question/12345/answer/11111",
         "unverified", False),  # 输入的是别人回答链接
        ("https://www.zhihu.com/question/12345",
         "https://www.zhihu.com/question/99999/answer/67890",
         "unverified", False),  # 落到其他问题下
        ("https://www.zhihu.com/question/12345",
         "https://example.test/question/12345/answer/67890",
         "unverified", False),  # 其他域名不能充当知乎回执
    ]
    for q, f, exp_outcome, exp_success in outcome_cases:
        r = classify_publish_outcome(q, f)
        assert r["outcome"] == exp_outcome, f"{f}: 期望 {exp_outcome}，实际 {r['outcome']}"
        assert r["success"] is exp_success, f"{f}: success 应为 {exp_success}"
    try:
        import playwright  # noqa: F401
        pw = "yes"
    except Exception:
        pw = "MISSING（需 pip install playwright && playwright install chromium）"
    print(f"zhihu_answer.py selftest: OK (playwright={pw})")
    return 0


def save_offline_review(question: str, content: str, fictional: bool = False) -> dict:
    import output_paths

    findings = content_guard.guard_or_die(content, exec_mode=False, label="知乎回答内容")
    blocked = sum(item.category in content_guard.BLOCK_CATEGORIES for item in findings)
    question, _ = content_guard.redact(question)
    output_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="知乎回答内审-", dir=output_paths.OUTPUTS_DIR))
    report = output_paths.validate_output_path(folder / "离线预演.md")
    lines = [
        "# 知乎回答本地预演", "",
        f"审核问题：{' '.join(question.splitlines())}", "",
        "本轮只检查本地稿件。未访问知乎、未建立平台草稿、未发布。", "",
        *(["虚构场景，仅供内部演练。", ""] if fictional else []),
        f"- 正文字符数（含标点和内部换行）：{len(content)}",
        f"- 疑似敏感信息：{blocked} 处。",
        f"- 制作措辞或模型名提醒：{len(findings) - blocked} 处。",
        "- 问题是否可回答、账号权限、平台编辑器与审核结果：未核验。",
    ]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = {
        "success": True, "offline": True, "published": False, "draft": False,
        "body_chars": len(content),
        "review": report.relative_to(output_paths.OUTPUTS_DIR.resolve()).as_posix(),
    }
    if not blocked:
        draft = output_paths.validate_output_path(folder / "待审回答.md")
        draft.write_text(content, encoding="utf-8")
        result["answer"] = draft.relative_to(output_paths.OUTPUTS_DIR.resolve()).as_posix()
    return result


def execute_answer(question_url: str, content: str, headed: bool, expected_account_id=None) -> dict:
    return publish_answer(question_url, content, headed=headed, dry_run=False, expected_account_id=expected_account_id)


def main():
    if "--selftest" in sys.argv[1:]:
        sys.exit(_selftest())
    parser = argparse.ArgumentParser(description="知乎问题回答发布工具")
    parser.add_argument("--selftest", action="store_true", help="离线自检")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--question", help="知乎问题 URL")
    target.add_argument("--question-text", help="提供问题文本，只做离线内审")
    target.add_argument("--operation-status", metavar="ID", help="仅查询原操作的本地记录")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--content-file", help="回答内容文件路径")
    source.add_argument("--answer-text", help="直接提供原回答文字，只做离线检查")
    parser.add_argument("--fictional", action="store_true", help="离线报告标记为虚构演练")
    parser.add_argument("--exec", action="store_true", dest="execute", help="仅提交新回答。遇已答、草稿或修改入口时保留原件并停止（默认 dry-run）")
    parser.add_argument("--allow-unsafe", action="store_true",
                        help="放行内容安全闸门（检出内部设置泄露也照发，谨慎）")
    parser.add_argument("--expected-account-id", help="仅允许当前已确认的知乎用户 ID 提交")
    parser.add_argument("--headed", action="store_true", help="有头浏览器模式（调试用）")
    args = parser.parse_args()

    if args.operation_status is not None:
        if any((args.content_file, args.answer_text is not None, args.fictional,
                args.execute, args.allow_unsafe, args.headed, args.expected_account_id)):
            parser.error("操作状态查询不接受发布或预演参数")
        sys.exit(_effects().status(EFFECT_KIND, args.operation_status))
    if args.content_file is None and args.answer_text is None:
        parser.error("请提供 --content-file 或 --answer-text")

    if args.question_text is not None:
        if args.execute or args.headed or args.expected_account_id or not args.question_text.strip():
            parser.error("离线内审需要问题文本，不进入编辑器或发布")
    elif args.answer_text is not None or args.fictional:
        parser.error("直接回答文字和虚构标记仅用于离线内审")

    if args.answer_text is not None:
        content = args.answer_text
    else:
        from output_paths import OutputPathError, source_path

        try:
            content_path = source_path(args.content_file, base=PROJECT_ROOT)
        except OutputPathError as exc:
            die(str(exc))
        if not content_path.is_file():
            die(f"内容文件不存在：{content_path}")
        content = content_path.read_text(encoding="utf-8").strip()
    if not content.strip():
        die("回答内容为空")

    if args.question_text is not None:
        result = save_offline_review(args.question_text.strip(), content, args.fictional)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    dry_run = not args.execute
    # 出站内容安全闸门：真发前扫描回答正文，检出内部设置泄露即阻止发布（dry-run 只告警）。
    content_guard.guard_or_die([content], exec_mode=not dry_run,
                               allow_unsafe=args.allow_unsafe, label="知乎回答内容")
    mode_label = "DRY-RUN" if dry_run else "EXEC"
    print(f"[{mode_label}] 知乎问题回答发布", file=sys.stderr)
    print(f"  问题: {args.question}", file=sys.stderr)
    print(f"  内容: {content_path} ({len(content)} 字)", file=sys.stderr)

    if dry_run:
        result = publish_answer(args.question, content, headed=args.headed, expected_account_id=args.expected_account_id)
    else:
        result = execute_answer(args.question, content, args.headed, args.expected_account_id)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result.get("success") else 1)


if __name__ == "__main__":
    main()
