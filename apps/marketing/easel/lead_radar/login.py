"""Keep a user-authorized browser session private to the lead radar."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

from .source import PLATFORMS, SnapshotUnavailable


class LoginSessions:
    def __init__(self, root: Path):
        self.root = root
        self.tasks = {}
        self.saves = {}
        self.results = {}

    def path(self, platform):
        return self.root / (platform + ".json")

    def status(self, platform):
        task = self.tasks.get(platform)
        if task and not task.done():
            return self.results.get(platform, "opening")
        return self.results.get(
            platform, "saved" if self.path(platform).is_file() else "missing"
        )

    def available(self, platform):
        return self.path(platform).is_file()

    def start(self, platform):
        if self.status(platform) in ("opening", "open"):
            return
        self.saves[platform] = asyncio.Event()
        self.results[platform] = "opening"
        self.tasks[platform] = asyncio.create_task(self.window(platform))

    async def window(self, platform):
        try:
            from playwright.async_api import Error, async_playwright
        except ImportError:
            self.results[platform] = "failed"
            return

        try:
            async with asyncio.timeout(300), async_playwright() as pw:
                browser = await pw.chromium.launch(
                    headless=False, chromium_sandbox=True
                )
                try:
                    context = await browser.new_context(
                        locale="zh-CN", accept_downloads=False
                    )
                    page = await context.new_page()
                    closed = asyncio.Event()
                    page.on("close", lambda _: closed.set())
                    host = PLATFORMS[platform][0]
                    await page.goto(
                        f"https://www.{host}/",
                        wait_until="domcontentloaded",
                        timeout=20000,
                    )
                    self.results[platform] = "open"
                    waiters = [
                        asyncio.create_task(self.saves[platform].wait()),
                        asyncio.create_task(closed.wait()),
                    ]
                    try:
                        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                        if not self.saves[platform].is_set():
                            self.results.pop(platform, None)
                            return
                        state = await context.storage_state()
                        state["cookies"] = [
                            cookie
                            for cookie in state["cookies"]
                            if cookie["domain"].lstrip(".") == host
                            or cookie["domain"].lstrip(".").endswith("." + host)
                        ]
                        state["origins"] = [
                            site
                            for site in state["origins"]
                            if site["origin"]
                            in (f"https://www.{host}", f"https://{host}")
                        ]
                        if not state["cookies"]:
                            self.results[platform] = "failed"
                            return
                        if platform == "douyin" and not any(
                            cookie["name"] in {"sessionid", "sessionid_ss"}
                            and cookie["value"]
                            for cookie in state["cookies"]
                        ):
                            self.results[platform] = "failed"
                            return
                        self.write(platform, state)
                        self.results[platform] = "saved"
                    finally:
                        for waiter in waiters:
                            waiter.cancel()
                        await asyncio.gather(*waiters, return_exceptions=True)
                finally:
                    await browser.close()
        except (Error, OSError, TimeoutError):
            self.results[platform] = "failed"

    def write(self, platform, state):
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.root, mode="w", encoding="utf-8", delete=False
        ) as handle:
            temp = Path(handle.name)
            try:
                json.dump(state, handle)
                handle.close()
                os.replace(temp, self.path(platform))
            finally:
                temp.unlink(missing_ok=True)

    async def save(self, platform):
        if self.status(platform) != "open":
            raise SnapshotUnavailable("blocked", "请先打开雷达登录窗口")
        self.saves[platform].set()
        await self.tasks[platform]
        return self.status(platform)

    async def clear(self, platform):
        task = self.tasks.pop(platform, None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.results.pop(platform, None)
        self.saves.pop(platform, None)
        self.path(platform).unlink(missing_ok=True)

    async def close(self):
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
