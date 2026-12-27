"""The operator owns the radar database. A separately authorized account supplies a browser."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException

from easel.dispatch_authority import readonly
from easel.operating_accounts_api import selected_account
from easel.source_accounts import collector_route, confirmed_collector
from .source import SnapshotUnavailable


class RadarScopes:
    def __init__(self, local, directory, check_live):
        self.local = local
        self.directory = directory
        self.check_live = check_live
        self.instances = {}
        local.scopes = self

    def for_account(self, account_id, generation=None):
        if not account_id:
            if generation is not None:
                raise HTTPException(409, "本地工作区没有绑定代次")
            return self.local
        from .service import Radar

        directory = self.directory()
        key = str(UUID(account_id))
        # An inbox lookup must not create or migrate either ledger.
        with readonly(directory.root / "accounts.sqlite3") as db:
            row = (
                db
                and db.execute(
                    "SELECT generation FROM account WHERE id=?", (key,)
                ).fetchone()
            )
        if not row:
            raise HTTPException(409, "雷达所属账号不可用")
        current = row["generation"]
        if generation is not None and (
            type(generation) is not int or generation != current
        ):
            raise HTTPException(409, "雷达所属账号已换绑，请刷新后再操作")
        owner = f"{key}_{current}"
        path = directory.root / "lead-radar" / owner / "review.sqlite3"
        key = (path, owner)
        if key not in self.instances:
            radar = Radar(path, self.local.source, self.local.clock)
            radar.scopes = self
            radar.workspace = owner
            self.instances.setdefault(key, radar)
        return self.instances[key]

    def request(self, request):
        selected = selected_account(self.directory(), request)
        radar = self.for_account(selected)
        expected = request.headers.get("X-Radar-Workspace")
        if (
            expected is not None or (selected and request.method != "GET")
        ) and expected != radar.workspace:
            raise HTTPException(409, "雷达工作区已变化，请切回原账号或刷新")
        return radar

    def scheduled(self):
        # The existing single scheduler visits only current, previously initialized stores.
        yield self.local
        for row in self.directory().list_accounts():
            radar = self.for_account(row["accountId"], row["bindingGeneration"])
            if radar.path.is_file():
                yield radar

    def check_owner(self, radar):
        if radar is self.local:
            return
        key, generation = radar.workspace.rsplit("_", 1)
        if self.for_account(key, int(generation)) is not radar:
            raise HTTPException(409, "雷达工作区已变化")
        if (
            radar.path.resolve()
            != self.directory().root.resolve()
            / "lead-radar"
            / radar.workspace
            / "review.sqlite3"
            or radar.path.exists()
            and radar.path.stat().st_nlink != 1
        ):
            raise HTTPException(409, "雷达记录目录异常，请核对本号数据")

    def route(self, radar, platform):
        self.check_owner(radar)
        return collector_route(
            self.directory(), platform, self.check_live, local=radar is self.local
        )

    def binding(self, radar, platform, pin):
        try:
            self.check_owner(radar)
            binding = confirmed_collector(
                self.directory(), platform, pin, self.check_live
            )
            self.check_owner(radar)
            return binding
        except HTTPException as error:
            raise SnapshotUnavailable(
                "blocked", "采集账号绑定或授权已失效，请重新核对"
            ) from error
