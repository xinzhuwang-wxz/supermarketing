#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""notify.py — 发布通知推送（飞书/钉钉/企业微信/Telegram/Slack/通用 webhook）。

内容发布成功/失败后，把结果推送到团队 IM 群机器人或任意 webhook。纯标准库实现，无第三方依赖。

支持渠道：
    feishu     飞书/Lark 群机器人（text / 富文本 post）
    dingtalk   钉钉群机器人（text，支持加签 secret）
    wecom      企业微信群机器人（text）
    telegram   Telegram Bot（sendMessage，需 token + chat_id）
    slack      Slack Incoming Webhook
    generic    任意 webhook：发 {"text": ...} 或自定义 JSON

子命令：
    send       发送通知
    selftest   自检（各渠道 payload 构造 + 离线签名检查）

用法举例：
    notify.py send --dry-run --channel feishu --webhook https://open.feishu.cn/... --text "已发布：本期视频"
    notify.py send --dry-run --channel dingtalk --webhook https://oapi.dingtalk.com/... --secret SECxxx --text "..."
    notify.py send --dry-run --channel telegram --token 123:ABC --chat-id 456 --text "..."
    notify.py send --dry-run --channel generic --webhook https://example.com/hook --text "..."
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import http.client
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_DEFAULT_PROXY = os.environ.get("EASEL_PROXY", "")  # lab 在 .env 设 EASEL_PROXY；不设则不走代理
CHANNELS = ("feishu", "dingtalk", "wecom", "telegram", "slack", "generic")

_EFFECT_KIND = "notification"


def _effects():
    project = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[4])
    if str(project) not in sys.path and (project / "easel" / "skill_effects.py").is_file():
        sys.path.insert(0, str(project))
    try:
        from easel import skill_effects
    except ImportError:
        _die("找不到 SuperMarketing 操作记录模块。请从产品工作区运行。")
    return skill_effects


def cmd_status(a) -> int:
    return _effects().status(_EFFECT_KIND, a.operation_id)


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _ensure_proxy() -> None:
    if _DEFAULT_PROXY and not any(os.environ.get(k) for k in
               ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY")):
        os.environ["https_proxy"] = _DEFAULT_PROXY
        os.environ["http_proxy"] = _DEFAULT_PROXY


def _dingtalk_sign(secret: str) -> str:
    """钉钉加签：返回 &timestamp=..&sign=.. 查询串。"""
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{secret}"
    h = hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(h).decode())
    return f"&timestamp={ts}&sign={sign}"


def build_payload(channel: str, text: str, title: str | None) -> dict:
    """构造各渠道消息体（纯函数，供测试）。"""
    if channel == "feishu":
        if title:
            return {"msg_type": "post", "content": {"post": {"zh_cn": {
                "title": title,
                "content": [[{"tag": "text", "text": text}]]}}}}
        return {"msg_type": "text", "content": {"text": text}}
    if channel == "dingtalk":
        body = text if not title else f"{title}\n{text}"
        return {"msgtype": "text", "text": {"content": body}}
    if channel == "wecom":
        body = text if not title else f"{title}\n{text}"
        return {"msgtype": "text", "text": {"content": body}}
    if channel == "telegram":
        body = text if not title else f"*{title}*\n{text}"
        return {"text": body, "parse_mode": "Markdown"}  # chat_id 运行时补
    if channel == "slack":
        return {"text": text if not title else f"*{title}*\n{text}"}
    # generic
    return {"text": text if not title else f"{title}\n{text}"}


def _post_json(url: str, payload: dict, timeout: int = 20) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", "User-Agent": "Easel-notify/0.1"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, ""


def cmd_send(a) -> int:
    if a.channel not in CHANNELS:
        _die(f"--channel 需为 {CHANNELS} 之一")
    if not a.text:
        _die("--text 通知内容必填")

    if a.channel == "telegram":
        if not a.token or not a.chat_id:
            _die("telegram 需 --token 与 --chat-id")
        url = f"https://api.telegram.org/bot{a.token}/sendMessage"
        payload = build_payload("telegram", a.text, a.title)
        payload["chat_id"] = a.chat_id
    else:
        if not a.webhook:
            _die(f"{a.channel} 需 --webhook")
        url = a.webhook
        payload = build_payload(a.channel, a.text, a.title)

    if a.dry_run:
        parts = urllib.parse.urlsplit(url)
        preview_url = f"{parts.scheme}://{parts.hostname}/…" if parts.hostname else "…"
        print(json.dumps({"url": preview_url, "payload": payload},
                         ensure_ascii=False, indent=2))
        return 0

    if not a.confirm_send:
        _die("尚未发送。请先用 --dry-run 预览，确认目标与正文后再使用 --confirm-send。")

    def submit():
        request_url = url
        try:
            if a.channel == "dingtalk" and a.secret:
                parts = urllib.parse.urlsplit(url)
                signed = _dingtalk_sign(a.secret).lstrip("&")
                query = f"{parts.query}&{signed}" if parts.query else signed
                request_url = parts._replace(query=query).geturl()
            _ensure_proxy()
            status, body = _post_json(request_url, payload)
        except (OSError, http.client.HTTPException, ValueError):
            return None
        if status == 200 and _is_ok(a.channel, body):
            return {"http_status": status}
        return None

    effects = _effects()
    try:
        record = effects.execute(_EFFECT_KIND, [a.channel, url, payload], a.operation_key, submit)
    except ValueError:
        _die("操作键无效或已用于不同的通知。")
    receipt = effects.receipt_or_exit(record)
    print(f"✅ HTTP {receipt['http_status']} · 推送成功")
    return 0


def _is_ok(channel: str, body: str) -> bool:
    """按渠道检查回执。通用 webhook 由 HTTP 状态确认。"""
    if channel == "generic":
        return True
    if channel == "slack":
        return body.strip() == "ok"
    try:
        j = json.loads(body)
    except json.JSONDecodeError:
        return False
    if not isinstance(j, dict):
        return False
    if channel == "telegram":
        return j.get("ok") is True
    code = j.get("StatusCode", j.get("code")) if channel == "feishu" else j.get("errcode")
    return type(code) is int and code == 0


def cmd_selftest(_a) -> int:
    print("notify 自检 ...", file=sys.stderr)
    # 1) payload 构造
    p = build_payload("feishu", "hello", None)
    assert p["msg_type"] == "text" and p["content"]["text"] == "hello"
    p = build_payload("feishu", "body", "标题")
    assert p["msg_type"] == "post", "飞书带标题应为 post 富文本"
    assert build_payload("dingtalk", "x", None)["msgtype"] == "text"
    assert build_payload("wecom", "x", None)["msgtype"] == "text"
    assert build_payload("slack", "x", None)["text"] == "x"
    assert build_payload("generic", "x", "T")["text"] == "T\nx"
    tg = build_payload("telegram", "x", None)
    assert tg["parse_mode"] == "Markdown"
    # 2) 钉钉签名格式
    sig = _dingtalk_sign("SECtest")
    assert sig.startswith("&timestamp=") and "&sign=" in sig, "钉钉签名格式错误"
    print("✅ selftest 通过（6 渠道 payload 构造 + 钉钉签名）")
    return 0


def cmd_preview(_a) -> int:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        raise SystemExit('请提供有效的本地通知数据。') from None
    if not isinstance(data, dict) or not isinstance(data.get('items'), list) or not data['items']:
        raise SystemExit('请提供至少一项已确认的交接状态。')
    if not isinstance(data.get('simulation', False), bool):
        raise SystemExit('请明确演练标记为 true 或 false。')
    items = data['items']
    for item in items:
        if not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key].strip()
                                             for key in ('title', 'status')):
            raise SystemExit('每项需要用户提供的名称和状态。')
    def cell(value):
        return html.escape(' '.join(value.split()), quote=False).replace('|', '&#124;')
    lines = ['# 内部交接通知草稿', '', '仅供本地审阅，未发送或设置通知渠道。']
    if data.get('simulation') is True:
        lines.append('来源：虚构演练。')
    lines.extend(['', '| 事项 | 已提供状态 |', '| --- | --- |'])
    lines.extend(f"| {cell(item['title'])} | {cell(item['status'])} |" for item in items)
    lines.extend(['', '其他状态、负责人及跟进安排待确认。'])
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared' / 'scripts'))
    from output_paths import OUTPUTS_DIR, validate_output_path

    outputs = OUTPUTS_DIR
    outputs.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix='内部通知草稿-', dir=outputs))
    file = validate_output_path(directory / '交接通知草稿.md', create_parent=True)
    file.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'file': file.relative_to(outputs).as_posix(), 'sent': False}, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="发布通知推送（飞书/钉钉/企微/Telegram/Slack/通用 webhook）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("send", help="发送通知")
    p.add_argument("--channel", required=True, choices=CHANNELS)
    p.add_argument("--webhook", help="webhook URL（telegram 除外）")
    p.add_argument("--text", help="通知正文")
    p.add_argument("--title", help="标题（可选）")
    p.add_argument("--secret", help="钉钉加签 secret（可选）")
    p.add_argument("--token", help="telegram bot token")
    p.add_argument("--chat-id", help="telegram chat id")
    p.add_argument("--dry-run", action="store_true", help="只打印将发送的 payload，不真发")
    p.add_argument("--operation-key", help="明确的新操作键；重试时沿用原键")
    p.add_argument("--confirm-send", action="store_true", help="已确认本次通知目标与正文")
    p.set_defaults(func=cmd_send)

    sub.add_parser('preview', help='只生成本地通知草稿，不设置渠道或发送').set_defaults(func=cmd_preview)
    p = sub.add_parser("status", help="查询原操作的本地状态")
    p.add_argument("operation_id")
    p.set_defaults(func=cmd_status)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
