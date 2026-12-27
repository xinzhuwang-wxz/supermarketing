"""Bounded launches for fresh browser contexts. Never select a user's persistent profile."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

LABEL = {"chromium": "完整 Chromium", "shell": "无头 Shell"}
REPAIR = "请在设置 → 环境安装中安装 Playwright Chromium，再重新检查。"


def candidates(*, render=False):
    if render:
        yield "shell"
    yield "chromium"


async def _launch(chromium, kind, *, headless, args=(), proxy=None):
    options = dict(headless=headless, chromium_sandbox=True, timeout=8000,
                   args=["--disable-extensions", "--disable-background-networking", *args])
    if kind != "shell":
        options["channel"] = kind
    if proxy:
        options["proxy"] = proxy
    return await chromium.launch(**options)


async def launch_fresh(chromium, *, headless=True, render=False, args=(), proxy=None):
    """Only retry launch, never navigation, login, cookie loading or a submitted action."""
    from playwright.async_api import Error

    for kind in candidates(render=render and headless):
        try:
            return await _launch(chromium, kind, headless=headless, args=args, proxy=proxy)
        except (Error, OSError, TimeoutError):
            continue
    raise OSError(REPAIR)


async def probe(*, full_only=False):
    from playwright.async_api import Error, async_playwright

    found = {}
    async with async_playwright() as pw:
        for kind in (("chromium",) if full_only else candidates(render=True)):
            try:
                browser = await _launch(pw.chromium, kind, headless=True,
                                        args=["--host-resolver-rules=MAP * ~NOTFOUND"])
                try:
                    context = await browser.new_context(offline=True, service_workers="block",
                                                        accept_downloads=False)
                    page = await context.new_page()
                    if page.url == "about:blank":
                        found[kind] = browser.version
                finally:
                    await browser.close()
            except (Error, OSError, TimeoutError):
                continue
    return found


def describe(found):
    return "，".join(f"{LABEL[kind]} {found.get(kind, '不可用')}" for kind in LABEL)


def discover():
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve())],
                                capture_output=True, text=True, timeout=35, check=True)
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


if __name__ == "__main__":
    try:
        found = asyncio.run(asyncio.wait_for(probe(full_only=sys.argv[1:] == ["pw"]), 28))
    except (ImportError, OSError, TimeoutError, RuntimeError):
        found = {}
    if len(sys.argv) == 1:
        print(json.dumps(found))
    else:
        kind = "chromium"
        if kind not in found:
            print("完整 Chromium 不可用。请安装 Playwright Chromium。" if sys.argv[1] == "pw" else REPAIR)
            sys.exit(1)
        version = f"{LABEL[kind]} {found[kind]}"
        if sys.argv[1] == "cft" and "shell" in found:
            version += " · Playwright 无头渲染可用"
        print(version)
