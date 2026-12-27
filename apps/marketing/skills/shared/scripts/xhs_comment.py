#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""xhs_comment.py — 小红书评论抓取 + 回复（Playwright，headless 可用）。

与 xhs_publish.py **共用同一持久化登录态**（XiaohongshuProfile）；登录用 xhs_publish.py login。
确定性 IO（抓评论/定位回复框/发送）在本脚本；回复文案由上层（agent 结合画像）给定，脚本不编内容。

子命令：check / fetch / reply / delete / post / reply-status / delete-status / post-status / plan / selftest
  - fetch：拦截 comment/page 接口响应 → 输出评论 JSON（含子评论）。
  - reply：按 [{id,nickname,reply}] 逐条回评；**默认 dry-run，加 --exec 需要原评论 ID**；原操作保留回执并防止重复提交。
真实抓取/回复需：playwright + chromium + 已登录 + 干净网络（小红书对代理出口常判风险，建议 --no-proxy）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content_guard  # noqa: E402  出站内容安全闸门

PROFILE_NAME = "XiaohongshuProfile"
EFFECT_KIND = "xhs-comment-reply"
ACTION_KINDS = {"reply": EFFECT_KIND, "delete": "xhs-comment-delete", "post": "xhs-comment-post"}
PROJECT_ROOT = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[3])
NOTE_ID = re.compile(r"[0-9a-zA-Z]+")
NOTE_PATH = re.compile(r"/(?:explore|discovery/item|item)/([0-9a-zA-Z]+)/?")

# 选择器/脚本集中维护（小红书改版时单点更新）。
SELECTORS = {
    # 评论作者昵称元素（删除流程使用）
    "author": ".author",
    "reply_control": "button, [role='button'], .reply",
    "reply_input": "[contenteditable='true'], textarea, input[type='text']",
    "reply_send": "button, [role='button']",
    # 发送按钮
    "send_btn": ["button:has-text('发送')", "text=发送", "[class*='send-btn']", "[class*='submit']"],
    # 未登录标志（出现则说明登录态失效）
    "login_hint": ".login-container, [class*='login-btn'], button:has-text('登录')",
    # 删除评论：某条评论上的「更多/···」触发（hover 后出现，多候选防御式，不用坐标）
    "comment_more": ["[class*='more']", "[class*='dots']", "[class*='icon-more']",
                     ".more-icon", "svg[class*='more']", "[class*='operation']"],
    # 主评论输入框（底部常驻，非点击「回复」后弹出；用于发顶层评论）
    "main_comment_input": [
        "[placeholder*='说点什么']",
        "[placeholder*='来聊聊']",
        "[placeholder*='说点']",
        ".comment-input-box [contenteditable='true']",
        ".note-comment [contenteditable='true']",
        "[class*='comment-input'] [contenteditable='true']",
        "[class*='comment-bar'] [contenteditable='true']",
        "[class*='commentInput'] [contenteditable='true']",
    ],
    # 评论输入区触发器（点击后弹出输入框）
    "comment_trigger": [
        "[class*='comment-bar']",
        "[class*='input-area']",
        "[class*='comment-input-box']",
        ".comment-input",
    ],
}

# 删除流程的文案（菜单项 / 确认按钮）——按文本匹配，跨改版稳，绝不用坐标
DELETE_MENU_TEXTS = ("删除评论", "删除")
CONFIRM_TEXTS = ("确定", "删除", "确认")

# 回复只接受 DOM 中明确暴露的评论 ID，且不把嵌套评论的控件归给外层。
_COMMENT_ROW = ".comment-item"
_COMMENT_LOCATOR_JS = """([selector, commentId]) => {
    const rows = [...document.querySelectorAll(selector)].filter(row => {
        const domId = row.id.startsWith('comment-') ? row.id.slice(8) : '';
        const dataId = row.getAttribute('data-comment-id') || '';
        return domId === commentId || dataId === commentId;
    });
    if (rows.length !== 1) return null;
    const row = rows[0];
    const domId = row.id.startsWith('comment-') ? row.id.slice(8) : '';
    const dataId = row.getAttribute('data-comment-id') || '';
    return domId && dataId && domId !== dataId ? null : row;
}"""
_REPLY_ROW_IDS_JS = """(row, [selector, text]) =>
    [...row.querySelectorAll(selector)].filter(child => {
        const content = child.querySelector('.content');
        return child.parentElement.closest(selector) === row
            && content?.closest(selector) === child
            && content.getClientRects().length
            && getComputedStyle(content).visibility === 'visible'
            && (text === null || content.textContent === text);
    }).map(child => {
        const domId = child.id.startsWith('comment-') ? child.id.slice(8) : '';
        const dataId = child.getAttribute('data-comment-id') || '';
        return domId && dataId && domId !== dataId ? '' : domId || dataId;
    }).filter(Boolean)
"""

# Only the exact comment row and a unique visible action may be used.
_MATCH_ROW_JS = """(row, [name, fragment]) => {
    const own = selector => [...row.querySelectorAll(selector)].find(
        el => el.closest('.comment-item') === row && el.getClientRects().length);
    const author = own('.author');
    const body = own('.content');
    return author?.textContent.trim() === name && (!fragment || !!body?.textContent.includes(fragment));
}"""
_CLICK_MENU_ITEM_JS = """(texts) => {
    const items = [...document.querySelectorAll("[class*='menu-item'], [role='menuitem'], .dropdown-item")]
        .filter(el => el.offsetParent !== null && texts.includes(el.textContent.trim()));
    if (items.length !== 1) return false;
    items[0].click();
    return true;
}"""
_CLICK_CONFIRM_JS = """(texts) => {
    const dialogs = [...document.querySelectorAll('[role=dialog], .dialog, .modal')]
        .filter(el => el.getClientRects().length && el.textContent.includes('删除'));
    if (dialogs.length !== 1) return false;
    const buttons = [...dialogs[0].querySelectorAll('button, [role=button], .btn')]
        .filter(el => el.offsetParent !== null && texts.includes(el.textContent.trim()));
    if (buttons.length !== 1) return false;
    buttons[0].click();
    return true;
}"""
_TOP_IDS_JS = """([actor, text]) => [...document.querySelectorAll('.comment-item')].flatMap(row => {
    if (row.parentElement.closest('.comment-item')) return [];
    const id = row.id.startsWith('comment-') ? row.id.slice(8) : '';
    const alternate = row.getAttribute('data-comment-id') || '';
    if (id && alternate && id !== alternate) return [];
    const content = row.querySelector('.content');
    if (text !== null && (!content?.getClientRects().length || content.closest('.comment-item') !== row ||
        content.textContent.trim() !== text || ![...row.querySelectorAll('a[href]')].some(a =>
            a.closest('.comment-item') === row && a.origin === location.origin &&
            a.pathname === '/user/profile/' + actor))) return [];
    return id || alternate ? [id || alternate] : [];
})"""
_AUTHOR_JS = """(row, actor) => [...row.querySelectorAll('a[href]')].some(a =>
    a.closest('.comment-item') === row && a.origin === location.origin && a.pathname === '/user/profile/' + actor)"""

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
    "--no-first-run", "--no-default-browser-check", "--mute-audio",
]


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _profile_dir(base: str | None) -> Path:
    root = Path(base).expanduser() if base else Path.home() / ".easel-browser-profiles"
    return root / PROFILE_NAME


def _proxy(explicit: str | None, disable: bool) -> str | None:
    if disable:
        return None
    if explicit:
        return explicit
    return os.environ.get("https_proxy") or os.environ.get("http_proxy") \
        or os.environ.get("EASEL_PROXY")


def _debug_on() -> bool:
    return bool(os.environ.get("EASEL_COMMENT_DEBUG"))


def _shot(page, name: str) -> None:
    """排错截图：仅 EASEL_COMMENT_DEBUG=1 时存到 outputs/_login/comment-*.png。"""
    if not _debug_on():
        return
    try:
        out = PROJECT_ROOT / "outputs" / "_login" / f"comment-{name}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out))
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 纯函数（可离线自测）
# --------------------------------------------------------------------------- #
def _norm_comment(c: dict, parent: str = "") -> dict:
    """把小红书评论接口的一个节点规范成稳定字段（schema 可能随改版变，故全用 .get 兜底）。"""
    ui = c.get("user_info") or c.get("user") or {}
    t = c.get("create_time") or c.get("time") or 0
    try:
        t = int(t)
    except (TypeError, ValueError):
        t = 0
    time_str = ""
    if t:
        ts = t / 1000 if t > 1_000_000_000_000 else t
        try:
            time_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
        except (ValueError, OSError):
            time_str = ""
    like = c.get("like_count") or c.get("liked_count") or c.get("like") or ""
    return {
        "id": c.get("id") or c.get("comment_id") or "",
        "nickname": ui.get("nickname") or ui.get("nick_name") or c.get("nickname") or "",
        "content": c.get("content") or c.get("text") or "",
        "time": t,
        "time_str": time_str,
        "loc": c.get("ip_location") or c.get("ip_location_name") or "",
        "like": str(like),
        "parent": parent,
    }


def _collect_comments(raw_pages: list, limit: int = 0) -> list[dict]:
    """从多个 comment/page 响应体里抽取并去重评论（含子评论）。"""
    seen: set[str] = set()
    out: list[dict] = []

    def _add(node: dict, parent: str = ""):
        n = _norm_comment(node, parent)
        if n["id"] and n["id"] not in seen:
            seen.add(n["id"])
            out.append(n)
        for sc in (node.get("sub_comments") or node.get("subComments") or []):
            _add(sc, parent=n["id"])

    for pg in raw_pages:
        if not isinstance(pg, dict):
            continue
        data = pg.get("data") if isinstance(pg.get("data"), dict) else pg
        comments = data.get("comments") if isinstance(data, dict) else None
        for c in comments or []:
            if isinstance(c, dict):
                _add(c)
    return out[:limit] if limit and limit > 0 else out


def _load_replied(path: str | None) -> tuple[set[str], set[str]]:
    legacy, scoped = set(), set()
    if path:
        try:
            entries = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            entries = []
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, str):
                    continue
                target = entry.removeprefix("target:")
                if target != entry and len(target) == 64 and all(c in "0123456789abcdef" for c in target):
                    scoped.add(target)
                else:
                    legacy.add(entry)
    return legacy, scoped


def _save_replied(path: str | None, operation_key: str) -> None:
    if not path:
        return
    from easel.file_lock import FileLock
    from easel.recovery import write_json

    try:
        cache = Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return
    try:
        with FileLock(cache.with_name(f".{cache.name}.lock")):
            legacy, scoped = _load_replied(str(cache))
            if operation_key not in scoped:
                write_json(cache, sorted(legacy) + [
                    "target:" + key for key in sorted(scoped | {operation_key})
                ])
    except (OSError, UnicodeError):
        pass


def _parse_replies(raw: str | None) -> list[dict]:
    if not raw:
        _die("--replies-json 必填（格式 [{id,nickname,reply}]）")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        _die(f"--replies-json 不是合法 JSON：{e}")
    if not isinstance(data, list):
        _die("--replies-json 应为数组 [{id,nickname,reply}]")
    out = []
    by_id = {}
    for i, r in enumerate(data, 1):
        if not isinstance(r, dict) or any(
            not isinstance(r.get(field), str) or not r[field].strip()
            for field in ("nickname", "reply")
        ):
            _die(f"第 {i} 条需要非空昵称和回复文本", 2)
        cid = r.get("id")
        if cid is not None and type(cid) not in (str, int):
            _die(f"第 {i} 条的原评论 ID 格式有误", 2)
        cid = "" if cid is None else str(cid).strip()
        row = {"id": cid, "nickname": r["nickname"], "reply": r["reply"]}
        if cid:
            if cid in by_id:
                if by_id[cid] != row:
                    _die(f"第 {i} 条与同一原评论的昵称或回复不一致，请先核对", 2)
                continue
            by_id[cid] = row
        out.append(row)
    return out


def _parse_targets(json_str: str | None, nickname: str | None, content: str | None) -> list[dict]:
    """解析要删除的评论目标：--targets-json '[{nickname,content?,id?}]'（批量）或 --nickname(+--content)（单条）。
    content 片段用于同名去歧义。纯函数、可离线自测。"""
    if json_str:
        try:
            data = json.loads(json_str)
        except json.JSONDecodeError:
            _die("--targets-json 不是合法 JSON")
        if not isinstance(data, list) or not data:
            _die("--targets-json 应为非空数组 [{id,nickname,content?}]", 2)
        out = []
        for i, t in enumerate(data):
            if (not isinstance(t, dict) or not isinstance(t.get("nickname"), str) or not t["nickname"].strip()
                    or type(t.get("id", "")) not in (str, int) or not isinstance(t.get("content", ""), str)):
                _die(f"第 {i + 1} 条需要有效的昵称、内容和原评论 ID", 2)
            out.append({"id": str(t.get("id") or "").strip(), "nickname": t["nickname"].strip(),
                        "content": t.get("content", "").strip()})
        return out
    if nickname:
        return [{"id": "", "nickname": str(nickname), "content": str(content or "")}]
    _die("需要 --targets-json 或 --nickname 指定要删除的评论", 2)


# --------------------------------------------------------------------------- #
# 浏览器
# --------------------------------------------------------------------------- #
def _launch(p, headed: bool, base: str | None, proxy: str | None):
    profile = _profile_dir(base)
    profile.mkdir(parents=True, exist_ok=True)
    args = list(LAUNCH_ARGS)
    kwargs = dict(headless=not headed, locale="zh-CN", args=args)
    if proxy:
        kwargs["proxy"] = {"server": proxy}
    else:
        # 显式直连：Chromium 级屏蔽系统/环境代理（开 VPN 也能用）——同抖音链兜底
        args.append("--no-proxy-server")
    return p.chromium.launch_persistent_context(str(profile), **kwargs)


def _open_note(page, note_id: str, token: str):
    page.goto(note_url(note_id, token), timeout=30000)
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(5000)


def _logged_in(page) -> bool:
    """best-effort：出现登录入口即视作未登录（登录态与 xhs_publish 共用）。"""
    try:
        el = page.query_selector(SELECTORS["login_hint"])
        return not (el and el.is_visible())
    except Exception:
        return True


def _scroll_comments(page, rounds: int) -> None:
    for _ in range(max(1, rounds)):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(900)
    page.evaluate("window.scrollTo(0, 400)")
    page.wait_for_timeout(800)


def _subject(context):
    """Confirm the signed-in consumer account used by the note, not a creator nickname."""
    from xhs_publish import EXPLORE_URL, _web_account_html

    try:
        response = context.request.get(EXPLORE_URL, timeout=4000, max_redirects=0)
        if response.status == 200 and response.url.rstrip("/") == EXPLORE_URL.rstrip("/"):
            account = _web_account_html(response.text())
            if account:
                return account["userId"]
    except Exception:
        pass
    return None


def _current(page, nid, actor):
    return bool(actor and _is_reply_note(page.url, nid) and _logged_in(page) and _subject(page.context) == actor)


def _reply_row(page, comment_id: str):
    row = page.evaluate_handle(_COMMENT_LOCATOR_JS, [_COMMENT_ROW, comment_id]).as_element()
    return row if row and row.is_visible() else None


def _reply_control(row, selector: str, label: str | None = None):
    matches = [
        item for item in row.query_selector_all(selector)
        if item.is_visible()
        and row.evaluate("(row, el) => el.closest('.comment-item') === row", item)
        and (label is None or item.inner_text().strip() == label)
    ]
    return matches[0] if len(matches) == 1 else None


def _do_reply(page, note_id: str, comment_id: str, text: str, actor: str):
    """核实原评论和编辑器，再通过本地操作记录提交一次。"""
    row = _reply_row(page, comment_id)
    reply = _reply_control(row, SELECTORS["reply_control"], "回复") if row else None
    if not reply:
        return None
    reply.click()
    row = _reply_row(page, comment_id)
    if not row:
        return None
    editor = _reply_control(row, SELECTORS["reply_input"])
    send = _reply_control(row, SELECTORS["reply_send"], "发送")
    if not editor or not send:
        return None

    editor.fill(text)
    if editor.evaluate("el => el.value ?? el.innerText") != text:
        return None
    before = set(row.evaluate(_REPLY_ROW_IDS_JS, [_COMMENT_ROW, None]))

    def submit():
        try:
            current = _reply_row(page, comment_id)
            if not _current(page, note_id, actor) or not current or not current.evaluate(
                    """(row, [button, editor, text]) =>
                        [button, editor].every(el => el.isConnected && el.closest('.comment-item') === row)
                        && (editor.value ?? editor.innerText) === text""",
                    [send, editor, text]):
                return None
            send.click()
            page.wait_for_timeout(1500)
            current = _reply_row(page, comment_id)
            if current and _is_reply_note(page.url, note_id):
                after = current.evaluate(_REPLY_ROW_IDS_JS, [_COMMENT_ROW, text])
                new_ids = [cid for cid in after if cid != comment_id and cid not in before]
                if len(new_ids) == 1:
                    added = _reply_row(page, new_ids[0])
                    if added and added.evaluate(_AUTHOR_JS, actor) is True:
                        return {"comment_id": comment_id, "reply_id": new_ids[0]}
        except Exception:
            pass
        return None

    return submit()


def _effects():
    if (PROJECT_ROOT / "easel" / "skill_effects.py").is_file() and str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    try:
        from easel import skill_effects
    except ImportError as e:
        _die(f"无法载入 SuperMarketing 操作记录模块：{e}。请使用产品运行环境。")
    return skill_effects


def _do_delete(page, note_id, target, actor):
    cid = target["id"]

    def checked_row():
        row = _reply_row(page, cid)
        if row and row.evaluate(_MATCH_ROW_JS, [target["nickname"], target["content"]]) is True:
            return row
        return None

    row = checked_row()
    if not row:
        return None
    row.scroll_into_view_if_needed()
    row.hover()
    page.wait_for_timeout(500)
    for selector in SELECTORS["comment_more"]:
        menu = _reply_control(row, selector)
        if menu:
            menu.click()
            break
    else:
        return None
    page.wait_for_timeout(600)
    _shot(page, "delete-menu")
    if not checked_row() or not _current(page, note_id, actor):
        return None
    if page.evaluate(_CLICK_MENU_ITEM_JS, list(DELETE_MENU_TEXTS)) is not True:
        return None
    page.wait_for_timeout(800)
    _shot(page, "delete-confirm")
    if checked_row():
        if not _current(page, note_id, actor) or page.evaluate(_CLICK_CONFIRM_JS, list(CONFIRM_TEXTS)) is not True:
            return None
        page.wait_for_timeout(1200)
    if not _current(page, note_id, actor):
        return None
    gone = page.evaluate("""cid => ![...document.querySelectorAll('.comment-item')].some(
        el => el.id === 'comment-' + cid || el.getAttribute('data-comment-id') === cid)""", cid)
    if gone is True:
        return {"comment_id": cid, "observation": "absent_after_delete"}
    return None


# --------------------------------------------------------------------------- #
# 命令
# --------------------------------------------------------------------------- #
def _parse_note_url(url: str, *, manager: bool = False) -> tuple[str, str]:
    """粘贴入口只收完整笔记链接。管理页还可提供站内相对路径或创作中心链接。"""
    if not isinstance(url, str) or not url or any(c.isspace() or ord(c) < 32 for c in url):
        return "", ""
    try:
        u = urlsplit(url)
        local = manager and url.startswith("/") and not url.startswith("//")
        if not local:
            host = u.netloc.lower()
            if u.scheme != "https" or not (host in {"www.xiaohongshu.com", "xiaohongshu.com"}
                                          or manager and host == "creator.xiaohongshu.com"):
                return "", ""
        match = NOTE_PATH.fullmatch(u.path)
        tokens = parse_qs(u.query, keep_blank_values=True, errors="strict").get("xsec_token", [""])
        if not match or len(tokens) != 1:
            return "", ""
        return match.group(1), tokens[0]
    except ValueError:
        return "", ""


def note_url(note_id: str, token: str) -> str:
    url = f"https://www.xiaohongshu.com/explore/{note_id}"
    return url + f"?xsec_token={quote(token, safe='=')}&xsec_source=pc_creatormng" if token else url


def manager_note_location(card: dict, token_map: dict) -> tuple[str, str]:
    """列表接口优先。仅当链接指向该卡片的笔记时才用它的 token。"""
    href_id, href_token = _parse_note_url(card.get("href"), manager=True)
    nid = card.get("noteId") or href_id
    if not isinstance(nid, str) or not NOTE_ID.fullmatch(nid):
        return "", ""
    return nid, token_map.get(nid) or (href_token if href_id == nid else "")


def _extract_note_tokens(data) -> dict:
    """递归遍历拦截到的接口 JSON，凡是同时含 note-id 与 xsec_token 的对象，收成 {note_id: token}。
    端点/字段路径无关——不依赖具体接口名或结构，抗改版，比从 DOM 的 <a href> 捞 token 可靠。"""
    out: dict = {}

    def walk(o):
        if isinstance(o, dict):
            nid = o.get("note_id") or o.get("noteId") or o.get("id") or ""
            tok = o.get("xsec_token") or o.get("xsecToken") or ""
            if isinstance(nid, str) and isinstance(tok, str) and nid and tok:
                out.setdefault(nid, tok)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return out


def _note_location(a) -> tuple[str, str]:
    nid = getattr(a, "note_id", "") or ""
    tok = getattr(a, "xsec_token", "") or ""
    url = getattr(a, "url", "") or ""
    if url:
        if nid or tok:
            _die("请只给 --url，或只给同一笔记的 --note-id 和 --xsec-token。", 2)
        nid, tok = _parse_note_url(url)
        if not nid:
            _die("请粘贴小红书 HTTPS 笔记完整链接，可先用 notes 查找。", 2)
    if nid and not NOTE_ID.fullmatch(nid):
        _die("--note-id 只能包含英文字母和数字，请用 notes 核对笔记。", 2)
    return nid, tok


def _resolve_note(a) -> tuple[str, str]:
    nid, tok = _note_location(a)
    if not nid or not tok:
        _die("缺笔记定位：给 `--url '<完整笔记链接>'`（自动解析），或同时给 --note-id 和 --xsec-token。"
             "不知道链接？先用 `notes` 子命令列出你的笔记。", 2)
    return nid, tok


def cmd_check(_a) -> int:
    ok = True
    try:
        from playwright.sync_api import sync_playwright
        print("✅ playwright 已安装")
        with sync_playwright() as p:
            path = p.chromium.executable_path
            print(f"✅ chromium 内核：{path}" if path and Path(path).exists()
                  else "❌ 未安装浏览器内核（playwright install chromium）")
            ok = bool(path and Path(path).exists())
    except Exception as e:
        print(f"❌ playwright/内核不可用：{e}")
        ok = False
    pd = _profile_dir(None)
    print(f"登录态目录：{pd}（{'存在' if pd.is_dir() else '不存在，先用 xhs_publish.py login 登录'}）")
    return 0 if ok else 3


def _comment_page(response, note_id):
    """Ignore unrelated traffic. A broken page for this note invalidates the whole export."""
    parsed = urlsplit(response.url)
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {
            "edith.xiaohongshu.com", "www.xiaohongshu.com"
    } or parsed.path != "/api/sns/web/v2/comment/page"):
        return None
    query = parse_qs(parsed.query, keep_blank_values=True)
    if query.get("note_id") != [note_id]:
        return None
    request = response.request
    if (request.method != "GET" or request.url != response.url or response.status != 200):
        raise ValueError("评论请求失败")
    body = response.json()
    if (not isinstance(body, dict) or type(body.get("code")) is not int or body["code"] != 0
            or body.get("success", True) is not True or body.get("error")):
        raise ValueError("平台未返回成功状态")
    data = body.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("comments"), list):
        raise ValueError("缺少评论列表")
    nodes = list(data["comments"])
    for item in (body, data):
        if any(item.get(k, note_id) != note_id for k in ("note_id", "noteId")):
            raise ValueError("评论页面与目标笔记不符")
    while nodes:
        node = nodes.pop()
        if (not isinstance(node, dict) or not isinstance(node.get("id") or node.get("comment_id"), str)
                or not (node.get("id") or node.get("comment_id")).strip()
                or any(node.get(k, note_id) != note_id for k in ("note_id", "noteId"))):
            raise ValueError("评论归属或编号异常")
        children = node.get("sub_comments") or node.get("subComments") or []
        if not isinstance(children, list):
            raise ValueError("子评论格式异常")
        nodes.extend(children)
    first = query.get("cursor", [""]) == [""]
    if not data["comments"] and first and (
            data.get("has_more") or data.get("hasMore")
            or str(data.get("total_count", "0")) != "0"):
        raise ValueError("首屏为空但平台仍有更多评论")
    return first, body


def cmd_fetch(a) -> int:
    nid, tok = _resolve_note(a)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        _die(f"需要 playwright：{e}", 3)
    raw_pages = []
    failed = False
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def _on_resp(resp):
            nonlocal failed
            try:
                result = _comment_page(resp, nid)
                if result is not None:
                    raw_pages.append(result)
            except Exception:
                failed = True
        page.on("response", _on_resp)
        try:
            _open_note(page, nid, tok)
            if not _logged_in(page):
                _die("评论页要求登录，请先核对账号。原文件未改动。", 4)
            if not _is_reply_note(page.url, nid):
                _die("打开的页面与请求笔记 ID 不一致", 2)
            actor = _subject(ctx)
            _scroll_comments(page, a.scroll)
            page.wait_for_timeout(1000)
            if not _logged_in(page) or actor != _subject(ctx) or not _is_reply_note(page.url, nid):
                _die("读取期间账号或笔记已变化，请核对原笔记", 4)
        finally:
            ctx.close()
    if failed or not any(first for first, _ in raw_pages):
        _die("未取得目标笔记的有效评论首屏或后续页面读取失败。请核对原笔记和登录状态，原文件未改动。", 4)
    try:
        comments = _collect_comments([body for _, body in raw_pages], a.max)
    except (AttributeError, TypeError, ValueError, OverflowError, RecursionError):
        _die("无法解析评论，原文件未改动。", 4)
    result = {"note_id": nid, "count": len(comments), "comments": comments, "account_id": actor}
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(payload, encoding="utf-8")
        print(f"✅ 抓到 {len(comments)} 条评论 → {a.out}")
    else:
        print(payload)
    return 0


_XHS_MY_NOTES_JS = """() => {
  const out = [];
  document.querySelectorAll('.note-card').forEach(c => {
    const titleEl = c.querySelector('.note-card__title');
    let noteId = '';
    try { noteId = (JSON.parse(c.getAttribute('data-impression') || '{}')
                    .noteTarget || {}).value?.noteId || ''; } catch (e) {}
    // 尽力从卡片内的链接里拿 xsec_token（列表页不一定带）
    let href = '';
    const a = c.querySelector("a[href*='xsec_token'], a[href*='/explore/'], a[href*='/item/']");
    if (a) href = a.href || '';
    const img = c.querySelector('.note-card__cover img, img');
    out.push({ title: (titleEl ? titleEl.textContent : '').trim().slice(0, 60),
               noteId, href, cover: img ? (img.src || '') : '' });
  });
  return out.slice(0, 20);
}"""


def cmd_notes(a) -> int:
    """列出「我」已发布的笔记（标题 + note_id + xsec_token），把「我的笔记→抓评论」一步打通。
    token 优先从**接口 JSON 响应**取（可靠，接口本就带），DOM 的 <a href> 仅作兜底。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        _die(f"需要 playwright：{e}", 3)
    notes: list = []
    token_map: dict = {}
    raw: list = []
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def _on_resp(resp):  # 拦截 note-manager 的 JSON 接口，从中取每篇的 xsec_token
            try:
                if "json" in ((resp.headers or {}).get("content-type", "")):
                    token_map.update(_extract_note_tokens(resp.json()))
            except Exception:
                pass
        page.on("response", _on_resp)
        try:
            page.goto("https://creator.xiaohongshu.com/new/note-manager",
                      wait_until="domcontentloaded", timeout=30000)
            if not _logged_in(page):
                print("⚠️ 疑似未登录（登录态与 xhs_publish 共用，先 xhs_publish.py login）", file=sys.stderr)
            try:
                page.wait_for_selector(".note-card", timeout=8000)
            except Exception:
                page.wait_for_timeout(1500)
            # 滚动触发懒加载：多拉几篇的列表接口（token 随接口返回）
            for _ in range(max(1, a.scroll)):
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(900)
            page.wait_for_timeout(800)
            raw = page.evaluate(_XHS_MY_NOTES_JS) or []
            _shot(page, "notes")
            if _debug_on():
                try:
                    (PROJECT_ROOT / "outputs" / "_login" / "comment-notes-dom.html").write_text(
                        page.content(), encoding="utf-8")
                except Exception:
                    pass
        finally:
            ctx.close()
    for n in raw:
        nid, tok = manager_note_location(n, token_map)
        notes.append({
            "note_id": nid, "title": n.get("title") or "(无标题)",
            "xsec_token": tok, "cover": n.get("cover") or "",
            "url": note_url(nid, tok) if nid and tok else "",
        })
    payload = json.dumps({"count": len(notes), "notes": notes}, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(payload, encoding="utf-8")
        print(f"✅ {len(notes)} 篇笔记 → {a.out}")
    else:
        print(payload)
    miss = [n for n in notes if not n["xsec_token"]]
    if miss:
        print(f"⚠️ {len(miss)}/{len(notes)} 篇未取到 xsec_token——抓这些的评论用 `fetch --url '<该笔记分享/打开链接>'`；"
              "或 EASEL_COMMENT_DEBUG=1 + --headed 看接口是否改版。", file=sys.stderr)
    return 0


def cmd_plan(a) -> int:
    replies = _parse_replies(a.replies_json)
    print(f"dry-run 预演（加 --exec 才真发）：将回复 {len(replies)} 条")
    for r in replies:
        tag = f"[{r['id'][:8]}] " if r["id"] else ""
        print(f"  → {tag}@{r['nickname']}：{r['reply']}")
    return 0


def _execute_item(page, actor, kind, nid, target, *, cache=None):
    """Pin one account, note and comment intent across interrupted batches."""
    if not _current(page, nid, actor):
        return None
    effects = _effects()
    owner = effects._fingerprint(["xiaohongshu", actor])
    identity = [owner, nid, target["text"] if kind == "post" else target["id"]]
    operation_key = effects._fingerprint(identity)
    request = [*identity, target.get("nickname"), target.get("content"), target.get("reply")]
    if cache and operation_key in cache:
        prior = effects._store().find(ACTION_KINDS[kind], "key:" + effects._fingerprint(operation_key))
        if not prior or prior["state"] == "prepared":
            print("本地回复清单已有该条记录，原回执缺失，已停止重复提交", file=sys.stderr)
            return None

    def submit():
        try:
            if not _current(page, nid, actor):
                return None
            if kind == "post":
                receipt = _do_post_comment(page, target["text"], nid, actor)
            elif kind == "delete":
                receipt = _do_delete(page, nid, target, actor)
            else:
                row = _reply_row(page, target["id"])
                if not row or row.evaluate(_MATCH_ROW_JS, [target["nickname"], ""]) is not True:
                    return None
                receipt = _do_reply(page, nid, target["id"], target["reply"], actor)
            if receipt and _current(page, nid, actor):
                return {**receipt, "accountFingerprint": owner, "note_id": nid}
        except Exception:
            pass  # The operation may have reached the platform.
        return None

    try:
        record = effects.execute(ACTION_KINDS[kind], request, operation_key, submit)
    except ValueError:
        prior = effects._store().find(ACTION_KINDS[kind], "key:" + effects._fingerprint(operation_key))
        print("该原评论已登记其他操作内容，请核对原记录。操作 ID " + (prior or {}).get("operation_id", "未知"), file=sys.stderr)
        return None
    receipt = record.get("receipt") or {}
    if (record["state"] in ("success", "remote_succeeded") and receipt.get("accountFingerprint") == owner
            and receipt.get("note_id") == nid and _current(page, nid, actor)):
        print(f"操作 ID {record['operation_id']} · 已核对", file=sys.stderr)
        return operation_key
    print(f"操作 ID {record['operation_id']} · 待核对", file=sys.stderr)
    return None


def _legacy_reply(effects, profile_base, nid, cid, legacy, cache):
    # Detect old path-only records for manual reconciliation, never as proof of identity.
    old = effects._fingerprint([str(_profile_dir(profile_base).resolve()), nid, cid])
    record = effects._store().find(EFFECT_KIND, "key:" + effects._fingerprint(old))
    return cid in legacy or old in cache or (record and record["state"] != "prepared")


def cmd_reply(a) -> int:
    replies = _parse_replies(a.replies_json)
    legacy, cache = _load_replied(a.replied_file)
    _note_location(a)
    content_guard.guard_or_die([r["reply"] for r in replies], exec_mode=bool(a.exec),
                               allow_unsafe=getattr(a, "allow_unsafe", False), label="小红书评论回复")
    if not a.exec:
        todo = [r for r in replies if r["id"] not in legacy]
        print(f"dry-run（加 --exec 才真发）：待回复 {len(todo)} 条，旧记录待核对 {len(replies)-len(todo)} 条")
        for r in todo:
            print(f"  → [{r['id']}] @{r['nickname']}：{r['reply']}")
        return 0
    if any(not row["id"] for row in replies):
        _die("--exec 需要每条评论的原 ID（来自 fetch）", 2)
    return _comment_batch(a, "reply", replies, legacy, cache)


def _comment_batch(a, kind, targets, legacy=None, cache=None):
    from playwright.sync_api import sync_playwright

    nid, tok = _resolve_note(a)
    if not targets or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", row["id"]) for row in targets):
        _die("执行前请用 fetch 核对每条评论的原 ID，删除时传 --comment-id 或 --targets-json 的 id", 2)
    confirmed = 0
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _open_note(page, nid, tok)
            if not _is_reply_note(page.url, nid):
                _die("打开的页面与请求笔记 ID 不一致", 2)
            actor = _subject(ctx)
            if not actor or not _logged_in(page) or getattr(a, "expected_account_id", actor) not in (None, actor):
                _die("未能确认小红书登录账号，未提交", 4)
            _scroll_comments(page, a.scroll)
            for index, row in enumerate(targets):
                if kind == "reply" and _legacy_reply(_effects(), a.profile_base, nid, row["id"], legacy, cache):
                    print(f"[{row['id']}] 旧回复缺少账号归属，请人工核对，未提交", file=sys.stderr)
                    continue
                key = _execute_item(page, actor, kind, nid, row, cache=cache)
                if not key:
                    print("原操作待核实，已暂停本批次。请按操作 ID 查询。", file=sys.stderr)
                    break
                if kind == "reply":
                    _save_replied(a.replied_file, key)
                confirmed += 1
                if index + 1 < len(targets):
                    page.wait_for_timeout(int(a.gap * 1000))
        finally:
            ctx.close()
    print(f"已核对 {confirmed} / {len(targets)} 条")
    return 0 if confirmed == len(targets) else 1


def _is_reply_note(url: str, note_id: str) -> bool:
    return (bool(note_id) and _parse_note_url(url)[0] == note_id
            and urlsplit(url).netloc.lower() == "www.xiaohongshu.com")


def cmd_delete(a) -> int:
    targets = _parse_targets(a.targets_json, a.nickname, a.content)
    _note_location(a)
    if a.targets_json and (a.nickname or a.content):
        _die("请仅使用批量参数或单条删除参数", 2)
    if getattr(a, "comment_id", None):
        if a.targets_json:
            _die("请在每个删除目标中单独提供 id", 2)
        targets[0]["id"] = a.comment_id.strip()
    if not a.exec:
        print(f"dry-run（逐项确认 ID 后加 --exec 才真删）：将删除 {len(targets)} 条评论")
        for target in targets:
            print(f"  → [{target['id'] or '待提供 ID'}] @{target['nickname']} {target['content']}")
        print("删除不可恢复，请先核对目标并获得明确确认。")
        return 0
    return _comment_batch(a, "delete", targets)


# JS：用 dispatchEvent 点击，绕过 subtree 拦截 pointer events（XHS .not-active 外包层结构）
_JS_CLICK_COMMENT_BOX = """
() => {
    // 匹配 XHS 评论输入区的外包层（.not-active 或内嵌 span 激活后的外包）
    const candidates = [
        document.querySelector('[class*="not-active"]'),
        document.querySelector('[class*="inner-when-not-active"]'),
        document.querySelector('[class*="comment-input"]'),
        document.querySelector('[class*="commentInput"]'),
        ...Array.from(document.querySelectorAll('[contenteditable="true"]')).filter(e => e.offsetParent !== null),
    ].filter(Boolean);
    for (const el of candidates) {
        el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
        return el.className || el.tagName;
    }
    return null;
}
"""


def _do_post_comment(page, text: str, note_id: str, actor: str) -> dict | None:
    """在当前打开的笔记页面发一条顶层评论。
    XHS 评论框是 .not-active 外包 + 内嵌 span，直接 click() 会被 subtree 拦截；
    改用 dispatchEvent 正确激活。"""
    # 1. 滚到评论区
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(1500)

    # 2. 激活评论框：优先用 Playwright force-click（绕过 subtree 拦截），降级到 JS dispatch
    not_active_el = page.query_selector('[class*="not-active"]')
    if not_active_el:
        try:
            not_active_el.click(force=True)   # force=True 绕过 span 子元素拦截
            print(f"  ℹ️ 已触发评论框（force-click）：{(not_active_el.get_attribute('class') or '')[:60]}")
        except Exception:
            triggered = page.evaluate(_JS_CLICK_COMMENT_BOX)
            if triggered:
                print(f"  ℹ️ 已触发评论框（JS）：{str(triggered)[:60]}")
    else:
        triggered = page.evaluate(_JS_CLICK_COMMENT_BOX)
        if triggered:
            print(f"  ℹ️ 已触发评论框（JS fallback）：{str(triggered)[:60]}")
    page.wait_for_timeout(1200)

    # 3. 找激活后的 contenteditable（外包应该已变 active；排除仍 not-active 的）
    inp = None
    active_selectors = [
        "[class*='commentInput'] [contenteditable='true']",
        "[class*='comment-input'] [contenteditable='true']",
        "[class*='active']:not([class*='not-active']) [contenteditable='true']",
        "[contenteditable='true']",
        "[class*='active'] [contenteditable]",
        "textarea",
    ]
    for sel in active_selectors:
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                inp = el
                break
        except Exception:
            continue

    # 4. 备用：再尝试一次常驻主评论输入框选择器
    if not inp:
        for sel in SELECTORS["main_comment_input"]:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    inp = el
                    break
            except Exception:
                continue

    if not inp:
        print("  ❌ 未找到可用评论输入框（加 --headed 观察页面结构）", file=sys.stderr)
        _shot(page, "post-no-input")
        return False

    if inp.evaluate("el => el.closest('.comment-item') !== null") is not False:
        return None
    before = set(page.evaluate(_TOP_IDS_JS, [actor, None]))
    inp.fill(text)
    if inp.evaluate("el => el.value ?? el.innerText") != text:
        return None
    buttons = [button for button in page.query_selector_all("button, [role=button]")
               if button.is_visible() and button.is_enabled() and button.inner_text().strip() == "发送"
               and button.evaluate("el => !el.closest('.comment-item')") is True]
    if len(buttons) != 1 or not _current(page, note_id, actor):
        return None
    if inp.evaluate("el => el.value ?? el.innerText") != text:
        return None
    buttons[0].click(timeout=5000)
    page.wait_for_timeout(2500)
    if not _current(page, note_id, actor):
        return None
    added = set(page.evaluate(_TOP_IDS_JS, [actor, text])) - before
    if len(added) == 1 and _reply_row(page, next(iter(added))):
        return {"comment_id": next(iter(added))}
    return None


def cmd_post(a) -> int:
    """在指定 XHS 笔记下发顶层评论（非回复某人）。默认 dry-run，加 --exec 才真发。
    支持 --batch-json '[{"url":"...","text":"..."}]' 批量；或 --url + --text 单条。"""
    # 解析批量任务
    tasks: list[dict] = []
    if a.batch_json:
        try:
            raw = json.loads(a.batch_json)
            if not isinstance(raw, list):
                _die("--batch-json 须为 JSON 数组 [{url, text}, ...]")
            for item in raw:
                if (not isinstance(item, dict) or not isinstance(item.get("url"), str)
                        or not isinstance(item.get("text"), str) or not item["text"].strip()):
                    _die("batch-json 每项须含 url 和 text", 2)
            tasks = raw
        except json.JSONDecodeError as e:
            _die(f"--batch-json JSON 解析失败：{e}")
    elif a.url and a.text:
        tasks = [{"url": a.url, "text": a.text}]
    else:
        _die("请提供 --batch-json 或同时提供 --url + --text")

    if not tasks:
        _die("批次不能为空", 2)
    for i, task in enumerate(tasks, 1):
        task["text"] = task["text"].strip()
        if not task["text"]:
            _die("评论内容不能为空", 2)
        task["note_id"], _ = _parse_note_url(task["url"])
        if not task["note_id"]:
            _die(f"第 {i} 条请提供小红书 HTTPS 笔记完整链接。", 2)

    # 出站内容安全闸门：逐条评论文本扫描内部设置泄露（dry-run 告警 / --exec 阻止）。
    content_guard.guard_or_die([t["text"] for t in tasks], exec_mode=bool(a.exec),
                               allow_unsafe=getattr(a, "allow_unsafe", False),
                               label="小红书顶层评论")

    # Dry-run 预演
    if not a.exec:
        print(f"dry-run（加 --exec 才真发）：待发 {len(tasks)} 条顶层评论\n")
        for i, t in enumerate(tasks, 1):
            print(f"  [{i}] 目标：{note_url(t['note_id'], '')}")
            print(f"       评论：{t['text']}")
            print()
        return 0

    # 真发
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        _die(f"需要 playwright：{e}", 3)

    confirmed = 0
    with sync_playwright() as p:
        ctx = _launch(p, a.headed, a.profile_base, _proxy(a.proxy, a.no_proxy))
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            actor = getattr(a, "expected_account_id", None)
            for i, task in enumerate(tasks):
                try:
                    page.goto(task["url"], wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(4000)
                    if not _is_reply_note(page.url, task["note_id"]) or not _logged_in(page):
                        print("无法核实当前笔记或登录账号，已暂停", file=sys.stderr)
                        break
                    if actor is None:
                        actor = _subject(ctx)
                    if not actor or not _execute_item(page, actor, "post", task["note_id"], task):
                        print("未确认本条评论结果，已暂停。请核对原账号和操作 ID。", file=sys.stderr)
                        break
                    confirmed += 1
                except Exception:
                    print("本批操作中断，请核对原操作记录", file=sys.stderr)
                    break
                if i + 1 < len(tasks):
                    page.wait_for_timeout(int(a.gap * 1000))
        finally:
            ctx.close()
    print(f"已核对 {confirmed} / {len(tasks)} 条")
    return 0 if confirmed == len(tasks) else 1


def cmd_selftest(_a) -> int:
    print("xhs_comment 自检（离线）...", file=sys.stderr)
    # 选择器字典
    for k in ("author", "reply_input", "send_btn", "login_hint"):
        assert k in SELECTORS and SELECTORS[k], f"缺选择器 {k}"
    # 路径可移植（不硬编码 /root）
    assert _profile_dir(None).name == PROFILE_NAME
    assert str(_profile_dir(None)).startswith(str(Path.home()))
    assert _profile_dir("/tmp/x").parent == Path("/tmp/x")
    # 代理逻辑
    assert _proxy(None, True) is None
    assert _proxy("http://x:1", False) == "http://x:1"
    # 评论规范化 + 去重 + 子评论 + 时间
    raw = [{"data": {"comments": [
        {"id": "a", "content": "顶", "create_time": 1700000000000,
         "user_info": {"nickname": "小明"}, "ip_location": "北京", "like_count": 3,
         "sub_comments": [{"id": "a1", "content": "同", "user_info": {"nickname": "小红"}}]},
        {"id": "a", "content": "重复应去重", "user_info": {"nickname": "x"}},
    ]}}]
    cs = _collect_comments(raw)
    assert len(cs) == 2, cs
    top = next(c for c in cs if c["id"] == "a")
    assert top["nickname"] == "小明" and top["loc"] == "北京" and top["like"] == "3"
    assert top["time_str"].startswith("20") and top["parent"] == ""
    assert next(c for c in cs if c["id"] == "a1")["parent"] == "a"
    assert len(_collect_comments(raw, limit=1)) == 1
    # 去重文件读写
    import tempfile
    tf = Path(tempfile.mkdtemp()) / "replied.json"
    fingerprint = "f" * 64
    tf.write_text(json.dumps(["x", "y", "target:" + fingerprint]), encoding="utf-8")
    assert _load_replied(str(tf)) == ({"x", "y"}, {fingerprint})
    assert _load_replied(None) == _load_replied("/no/such") == (set(), set())
    # replies-json 校验
    assert _parse_replies('[{"nickname":"n","reply":"r","id":"1"}]')[0]["id"] == "1"
    for bad in ('[{"nickname":"n"}]', 'not json', '{}'):
        try:
            _parse_replies(bad)
            raise AssertionError(f"未校验：{bad}")
        except SystemExit:
            pass
    # 笔记链接解析（--url 便捷入口）
    nid, tok = _parse_note_url(
        "https://www.xiaohongshu.com/explore/000000000000000000000000?xsec_token=ABC%3D&xsec_source=pc")
    assert nid == "000000000000000000000000" and tok == "ABC=", (nid, tok)
    assert _parse_note_url("https://x.com/discovery/item/deadbeef01?xsec_token=T1") == ("", "")
    assert _parse_note_url("https://www.xiaohongshu.com/discovery/item/n1?xsec_token=T1") == ("n1", "T1")
    assert _parse_note_url("/item/n1?xsec_token=T1", manager=True) == ("n1", "T1")
    assert _parse_note_url("") == ("", "")
    assert _parse_note_url("https://www.xiaohongshu.com/explore/xyz")[1] == ""  # 无 token
    # _resolve_note：--url 补全、缺失报错
    class _A:  # noqa: E301
        note_id = xsec_token = ""
        url = "https://www.xiaohongshu.com/explore/n1?xsec_token=tk1"
    assert _resolve_note(_A()) == ("n1", "tk1")
    class _B:  # noqa: E301
        note_id = "n2"
        xsec_token = "tk2"
        url = ""
    assert _resolve_note(_B()) == ("n2", "tk2")
    class _C:  # noqa: E301
        note_id = xsec_token = url = ""
    try:
        _resolve_note(_C())
        raise AssertionError("缺定位未报错")
    except SystemExit:
        pass
    # 删除目标解析
    assert _parse_targets('[{"nickname":"n","content":"顶"}]', None, None)[0]["content"] == "顶"
    assert _parse_targets(None, "小明", "好文")[0] == {"id": "", "nickname": "小明", "content": "好文"}
    assert _parse_targets(None, "小明", None)[0]["content"] == ""
    for bad in ('[{"content":"x"}]', 'not json', '{}'):
        try:
            _parse_targets(bad, None, None)
            raise AssertionError(f"未校验：{bad}")
        except SystemExit:
            pass
    try:
        _parse_targets(None, None, None)
        raise AssertionError("无目标未报错")
    except SystemExit:
        pass
    # 删除相关常量齐备
    assert DELETE_MENU_TEXTS and CONFIRM_TEXTS and SELECTORS.get("comment_more")
    # 接口 JSON 里递归提取 note→token（可靠取 token 的核心）
    sample = {"data": {"notes": [
        {"note_id": "n1", "xsec_token": "tk1", "display_title": "x"},
        {"id": "n2", "xsecToken": "tk2"},
        {"noteId": "n3"},  # 无 token 不收
    ], "cursor": "c"}}
    tm = _extract_note_tokens(sample)
    assert tm == {"n1": "tk1", "n2": "tk2"}, tm
    assert _extract_note_tokens([]) == {} and _extract_note_tokens("x") == {}
    print("✅ selftest 通过（选择器 + 可移植路径 + 代理 + 评论解析/去重/子评论 + replied 文件 + 入参校验 + 链接解析/note定位 + 删除目标解析 + 接口token提取）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="小红书评论抓取+回复（Playwright，headless 可用）")
    sub = ap.add_subparsers(dest="cmd")

    def add_common(p):
        p.add_argument("--profile-base", help="登录态根目录（默认 ~/.easel-browser-profiles）")
        p.add_argument("--proxy", help="外网代理（默认取 env）")
        p.add_argument("--no-proxy", action="store_true", help="禁用代理（小红书建议直连）")
        p.add_argument("--headed", action="store_true", help="有头模式（首次校验/排错）")

    def add_note(p):
        p.add_argument("--url", help="完整笔记链接（自动解析 note-id 与 xsec_token，推荐，粘贴即用）")
        p.add_argument("--note-id", help="笔记 id（也可用 --url 代替）")
        p.add_argument("--xsec-token", help="链接里的 xsec_token（也可用 --url 代替）")
        p.add_argument("--scroll", type=int, default=8, help="滚动加载轮数（默认 8）")

    sub.add_parser("check", help="检查 playwright/内核/登录态目录").set_defaults(func=cmd_check)

    pn = sub.add_parser("notes", help="列出我已发布的笔记（标题+note_id+从接口取的 token）")
    add_common(pn)
    pn.add_argument("--scroll", type=int, default=4, help="滚动加载轮数（触发更多列表接口，默认 4）")
    pn.add_argument("--out", help="输出 JSON 文件（默认打印 stdout）")
    pn.set_defaults(func=cmd_notes)

    pf = sub.add_parser("fetch", help="抓评论 → JSON（--url 或 --note-id+--xsec-token）",
                        description="只读取指定笔记的成功响应。首屏缺失或读取失败时停止，不写空结果。")
    add_common(pf)
    add_note(pf)
    pf.add_argument("--max", type=int, default=0, help="最多保留条数（0=全部）")
    pf.add_argument("--out", help="输出 JSON 文件（默认打印 stdout）")
    pf.set_defaults(func=cmd_fetch)

    pr = sub.add_parser("reply", help="回复评论（默认 dry-run，加 --exec 真发）")
    add_common(pr)
    add_note(pr)
    pr.add_argument("--replies-json", help="[{id,nickname,reply}]（--exec 必须提供原评论 ID）")
    pr.add_argument("--exec", action="store_true", help="真正发送（默认 dry-run 预演）")
    pr.add_argument("--allow-unsafe", action="store_true",
                    help="放行内容安全闸门（检出内部设置泄露也照发，谨慎）")
    pr.add_argument("--replied-file", help="已确认回复记录文件，按平台账号、笔记和原评论 ID 核对，旧记录需人工核实")
    pr.add_argument("--gap", type=float, default=4.0, help="每条回复间隔秒数（默认 4，防风控）")
    pr.set_defaults(func=cmd_reply)
    for action, kind in ACTION_KINDS.items():
        status = sub.add_parser(action + "-status", help="按操作 ID 在本机查询单条回执")
        status.add_argument("operation_id")
        status.set_defaults(func=lambda args, effect_kind=kind: _effects().status(effect_kind, args.operation_id))

    pd = sub.add_parser("delete", help="删除评论（默认 dry-run，加 --exec 才真删；不可恢复）")
    add_common(pd)
    add_note(pd)
    pd.add_argument("--targets-json", help="[{id,nickname,content?}] 批量目标，执行时逐条核对 ID")
    pd.add_argument("--comment-id", help="单条删除时由 fetch 读到的原评论 ID")
    pd.add_argument("--nickname", help="单条删除：评论作者昵称")
    pd.add_argument("--content", help="单条删除：内容片段（同名去歧义，可选）")
    pd.add_argument("--exec", action="store_true", help="真正删除（默认 dry-run 预演）")
    pd.add_argument("--gap", type=float, default=4.0, help="每条删除间隔秒数（默认 4，防风控）")
    pd.set_defaults(func=cmd_delete)

    pp = sub.add_parser("plan", help="离线预览将回复什么（不启浏览器）")
    pp.add_argument("--note-id", help="（占位，可选）")
    pp.add_argument("--replies-json", help="[{id,nickname,reply}]")
    pp.set_defaults(func=cmd_plan)

    ppost = sub.add_parser("post", help="在任意笔记下发顶层评论（默认 dry-run，加 --exec 真发）")
    add_common(ppost)
    ppost.add_argument("--url", help="单条：笔记完整链接")
    ppost.add_argument("--text", help="单条：评论文案")
    ppost.add_argument("--batch-json",
                       help='批量：JSON 数组 [{"url":"...","text":"..."}]')
    ppost.add_argument("--exec", action="store_true", help="真正发送（默认 dry-run 预演）")
    ppost.add_argument("--allow-unsafe", action="store_true",
                       help="放行内容安全闸门（检出内部设置泄露也照发，谨慎）")
    ppost.add_argument("--gap", type=float, default=6.0,
                       help="每条间隔秒数（默认 6，防风控）")
    ppost.set_defaults(func=cmd_post)
    for command in (pr, pd, ppost):
        command.add_argument("--expected-account-id", help="限定已确认的小红书账号 ID，与当前登录身份核对")

    sub.add_parser("selftest", help="离线自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
