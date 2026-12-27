#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""login_state.py — 登录状态文件协议（web_publisher / xhs_publish 共用）。

登录 runner 是长流程（起浏览器→出二维码→等扫码→持久化），Web 后端不直接管浏览器，
只**读这个 JSON 文件**判断进度。原子写，避免读到半截。

状态机：starting → qr_ready → [scanned] → [sms_required → verifying] → success | expired | error
（sms_required：扫码后平台风控要求短信验证，runner 等前端回填验证码——见 read_sms_code；
  verifying：已拿到验证码、正在提交校验，前端显示转圈；校验失败会退回 sms_required 让重输）
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from uuid import uuid4

STATES = ("starting", "qr_ready", "window_login", "scanned", "sms_required", "verifying",
          "success", "expired", "error")


def configure_stdio() -> None:
    """让登录日志在 Windows GBK 终端和重定向文件中都能输出中文、emoji。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def read_sms_code(path: str | None) -> str:
    """读并消费一次性短信验证码文件（前端提交后由 Web 后端写入）。

    约定：路径为 outputs/_login/<platform>.code，内容为纯数字验证码。
    读到后立即删除（消费一次），返回验证码；无文件/为空返回 ""。
    """
    if not path or not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            code = f.read().strip()
    except (OSError, UnicodeError):
        return ""
    try:
        os.unlink(path)
    except OSError:
        pass
    return code


def publish_sms_lock(code_file):
    from easel.file_lock import FileLock

    path = Path(code_file)
    return FileLock(path.with_name(path.name + ".lock"))


def queue_publish_sms(code_file, code: str) -> None:
    """Write the first queued code while the caller owns the mailbox lock."""
    path = Path(code_file)
    if path.exists():
        raise FileExistsError(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(code)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def offer_publish_sms(code_file, status_file, message: str) -> None:
    with publish_sms_lock(code_file):
        read_sms_code(str(code_file))
        write_status(status_file, "sms_required", message, challenge_id=uuid4().hex)


def take_publish_sms(code_file, status_file) -> str:
    with publish_sms_lock(code_file):
        code = read_sms_code(str(code_file))
        if code:
            challenge_id = read_status(status_file).get("challengeId") if status_file else None
            write_status(status_file, "verifying", "正在验证验证码…", challenge_id=challenge_id)
        return code


def write_status(path: str | None, state: str, message: str = "", qr: str = "", *,
                 challenge_id: str | None = None,
                 publication_observation: dict | None = None,
                 account_fingerprint: str | None = None) -> None:
    """原子写登录状态。path 为空则跳过（CLI 直跑不需要文件时）。"""
    if not path:
        return
    data = {"state": state, "message": message, "qr": qr, "ts": int(time.time())}
    if attempt := os.environ.get("SUPERMARKETING_LOGIN_ATTEMPT_ID"):
        data["attemptId"] = attempt
    if challenge_id is not None:
        data["challengeId"] = challenge_id
    if publication_observation is not None:
        data["publicationObservation"] = publication_observation
    if account_fingerprint is not None:
        data["accountFingerprint"] = account_fingerprint
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_status(path: str) -> dict:
    """读登录状态；不存在或损坏返回 unknown。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("state") in STATES:
            return data
    except (OSError, ValueError):
        pass
    return {"state": "unknown", "message": "", "qr": "", "ts": 0}
