"""Read an operator-provisioned statistics snapshot for exactly one bound account."""

from datetime import datetime, timezone
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool


class Snapshot(BaseModel):
    accountId: UUID
    bindingGeneration: int = Field(ge=1)
    platform: str = Field(min_length=1, max_length=100)
    subject: str = Field(min_length=1, max_length=240)
    observationId: str = Field(min_length=1, max_length=200)
    observedAt: AwareDatetime
    followers: int | None = Field(default=None, ge=0, strict=True)
    likes: int | None = Field(default=None, ge=0, strict=True)
    posts: int | None = Field(default=None, ge=0, strict=True)


def read_snapshot(binding):
    """Validate the provisioned snapshot without recording an observation."""
    try:
        with (binding.directory / "analytics-snapshot.json").open("rb") as f:
            raw = f.read(65537)
        if len(raw) > 65536:
            raise ValueError
        snap = Snapshot.model_validate_json(raw)
    except FileNotFoundError:
        raise HTTPException(409, "此账号绑定尚无本地统计快照") from None
    except (OSError, ValueError, ValidationError):
        raise HTTPException(422, "本地统计快照格式无效") from None
    if (
        str(snap.accountId),
        snap.bindingGeneration,
        snap.platform,
        snap.subject,
    ) != (binding.account_id, binding.generation, binding.platform, binding.subject):
        raise HTTPException(409, "统计快照与绑定身份不一致")
    if all(v is None for v in (snap.followers, snap.likes, snap.posts)):
        raise HTTPException(422, "快照没有可用指标")
    if snap.observedAt > datetime.now(timezone.utc):
        raise HTTPException(422, "快照观察时间不得晚于当前时间")
    return snap


def record_snapshot(directory, active, request, binding, snap, source):
    account, generation = binding.account_id, binding.generation
    if active(request) != account:
        raise HTTPException(403, "当前所选经营账号与请求不同")
    with directory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        current_binding = directory._resolve(directory._row(db, account), generation, "collect")
        if current_binding != binding:
            raise HTTPException(409, "采集期间绑定已变更，请重试")
        if snap is None:
            snap = read_snapshot(binding)
        db.execute("""CREATE TABLE IF NOT EXISTS account_stat_sample(
            account TEXT REFERENCES account(id),generation INTEGER,event TEXT,body TEXT,
            PRIMARY KEY(account,generation,event))""")
        snap = snap.model_copy(
            update={"observedAt": snap.observedAt.astimezone(timezone.utc)}
        )
        body = json.dumps(
            snap.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
        )
        prior = db.execute(
            "SELECT body FROM account_stat_sample WHERE account=? AND generation=? AND event=?",
            (account, generation, snap.observationId),
        ).fetchone()
        if prior and prior[0] != body:
            raise HTTPException(409, "同一观察标识已有不同内容")
        db.execute(
            "INSERT OR IGNORE INTO account_stat_sample VALUES(?,?,?,?)",
            (account, generation, snap.observationId, body),
        )
        # Accept the trusted event atomically with the original sample. Reconciliation never calls a collector.
        from .feedback_inbox import receive_stats
        receive_stats(db, binding, snap)
    with directory.db() as db:
        db.execute("BEGIN")
        if active(request) != account or directory._resolve(directory._row(db, account), generation, "collect") != binding:
            raise HTTPException(409, "统计已接收，账号或授权已变化，请在原账号查回")
        return project_history(db, binding, source)


def project_history(db, binding, source):
    from account_stats import growth_windows

    account, generation = binding.account_id, binding.generation
    history = []
    for row in db.execute(
        "SELECT body FROM account_stat_sample WHERE account=? AND generation=? ORDER BY rowid",
        (account, generation),
    ):
        rec = Snapshot.model_validate_json(row[0])
        history.append(
            {
                **rec.model_dump(mode="json"),
                "ts": rec.observedAt.timestamp(),
            }
        )
    if not history:
        return None
    history.sort(key=lambda item: (datetime.fromisoformat(item["observedAt"]), item["observationId"]))
    current = history[-1]
    prior = [item for item in history[:-1] if item["ts"] < current["ts"]]
    return {
        "source": source,
        "accountId": account,
        "generation": generation,
        "subject": binding.subject,
        "count": len(history),
        "current": {**current, "ts": int(current["ts"])},
        "growth": growth_windows(prior, current),
    }


def read_history(directory, active, request, account, generation):
    if active(request) != account:
        raise HTTPException(403, "请先选择该经营账号")
    with directory.db() as db:
        db.execute("BEGIN")
        binding = directory._resolve(directory._row(db, account), generation, "collect", history_only=True)
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_stat_sample'"
        ).fetchone()
        if table is None:
            return None
        return project_history(db, binding, "已保存的本号统计")


def routes(directory, active, collect_live=None, *, check_live=None):
    def prevent_caching(response: Response):
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(dependencies=[Depends(prevent_caching)])

    @router.get("/{account_id}/analytics-readiness")
    async def readiness(account_id: UUID, generation: int, request: Request):
        account = str(account_id)
        if await run_in_threadpool(active, request) != account:
            raise HTTPException(403, "请先选择该经营账号")
        result = {"accountId": account, "generation": generation, "mode": None}
        try:
            binding = await run_in_threadpool(directory.resolve, account, generation, "collect")
            if binding.mode == "simulation":
                result["mode"] = "simulation"
                await run_in_threadpool(read_snapshot, binding)
                reason = "本地模拟绑定快照可读取。"
            else:
                result["mode"] = "live"
                if collect_live is None or check_live is None:
                    raise HTTPException(409, "该绑定尚无已配置的平台采集入口")
                check_live(binding)
                reason = "本机绑定符合采集条件，读取时会核验平台登录和主体。"
        except HTTPException as error:
            return {**result, "status": "blocked", "reason": error.detail}
        return {**result, "status": "ready", "reason": reason}

    @router.get("/{account_id}/analytics-history")
    async def history(account_id: UUID, generation: int, request: Request):
        return await run_in_threadpool(read_history, directory, active, request, str(account_id), generation)

    @router.get("/{account_id}/analytics")
    async def collect(account_id: UUID, generation: int, request: Request):
        account = str(account_id)
        if await run_in_threadpool(active, request) != account:
            raise HTTPException(403, "请先选择该经营账号")
        binding = await run_in_threadpool(directory.resolve, account, generation, "collect")
        if binding.mode == "simulation":
            snap, source = None, "本地模拟绑定快照"
        elif collect_live is not None:
            snap = await collect_live(binding)
            source = "绑定账号平台采集"
        else:
            raise HTTPException(409, "该绑定尚无已配置的平台采集入口")
        return await run_in_threadpool(record_snapshot, directory, active, request, binding, snap, source)

    return router
