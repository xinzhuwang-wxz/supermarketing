"""Account-scoped lead discovery and local review."""

import hashlib
import os
from pathlib import Path

from .api import routes as routes
from .login import LoginSessions
from .provider import MAX_REQUESTS, JustOneSource
from .public import PublicSource
from .service import Radar
from .source import SnapshotSource, SnapshotUnavailable


class Sources:
    def __init__(self, snapshot, public, provider, login):
        self.snapshot, self.public, self.provider = snapshot, public, provider
        self.login = login

    def availability(self):
        return {
            "snapshot": self.snapshot.directory is not None,
            "justoneapi": bool(self.provider.key),
            "request_limit": MAX_REQUESTS,
        }

    async def read(self, platform, account, now, rules, previous, *, account_link=None, radar=None, route=None):
        mode = rules.source_mode
        if mode == "snapshot" or (
            platform == "xiaohongshu"
            and mode == "auto"
            and (route is None or route["choice"]["role"] == "legacy")
            and self.snapshot.exists(platform, account)
        ):
            return self.snapshot.read(platform, account, now), previous
        if mode == "justoneapi":
            return await self.provider.read(platform, account, now, rules, previous)
        managed = route is not None and route["choice"]["role"] != "legacy"
        state = None if managed or not self.login.available(platform) else str(self.login.path(platform))

        async def authenticated():
            if managed:
                from easel import account_auth

                if not route["confirmed"]:
                    raise SnapshotUnavailable("blocked", "请先在雷达设置中确认有效的采集账号")
                pin = route["pinned"]
                async with account_auth.command_lock(pin["accountId"], pin["generation"]):
                    binding = radar.scopes.binding(radar, platform, pin)
                    result = await self.public.read(
                        platform, account, now, rules, previous,
                        binding=binding, account_link=account_link,
                    )
                    if radar.scopes.binding(radar, platform, pin) != binding:
                        raise SnapshotUnavailable("blocked", "采集身份已变化，未保存本次结果")
                    return result
            if not state:
                raise SnapshotUnavailable("blocked", "监控作者需要先在雷达连接此平台。单篇抖音作品可直接免登检查")
            return await self.public.read(
                platform, account, now, rules, previous,
                storage_state=state, account_link=account_link,
            )

        if platform == "douyin" or mode == "login":
            return await authenticated()
        try:
            public, progress = await self.public.read(
                platform, account, now, rules, previous, account_link=account_link
            )
        except SnapshotUnavailable:
            if mode != "auto" or not (managed or state):
                raise
            return await authenticated()
        incomplete = public.discovery_status != "ready" or any(
            post.comments_status != "ready" for post in public.posts
        )
        usable = any(
            post.comments or post.comments_status == "ready" for post in public.posts
        )
        if mode == "auto" and (managed or state) and incomplete and not usable:
            try:
                logged_in, login_progress = await authenticated()
            except SnapshotUnavailable as error:
                return public.model_copy(
                    update={"detail": public.detail + "；登录态补采：" + str(error)}
                ), progress
            if logged_in.discovery_status == "ready" or logged_in.posts:
                return logged_in, login_progress
        return public, progress

    async def read_work(self, platform, url, post_id, now):
        return await self.public.read_work(platform, url, post_id, now)


def create_radar(project):
    source = os.environ.get("SUPERMARKETING_LEAD_RADAR_SOURCE_DIR")
    workspace = hashlib.sha256(str(project.resolve()).encode()).hexdigest()[:20]
    private = (
        Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
        / "supermarketing/lead-radar"
        / workspace
    )
    return Radar(
        private / "review.sqlite3",
        Sources(
            SnapshotSource(Path(source) if source else None),
            PublicSource(),
            JustOneSource(
                os.environ.get("SUPERMARKETING_LEAD_RADAR_JUSTONEAPI_TOKEN", "").strip()
            ),
            LoginSessions(private / "browser-login"),
        ),
    )
