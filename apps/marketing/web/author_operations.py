"""Account writing preferences and local, draft-only editorial scheduling."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import json
import logging
import re
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from easel.manual_publish import PLATFORMS
from easel.manuscript_adaptations import Adaptation
from easel.manuscript_channels import DEFAULT_FORMAT
from easel.operating_accounts_api import selected_account, token_digest
from easel.recovery_fence import require_dispatch, verify_restore_anchor
from easel.scheduled_effects import offline_enabled
from easel.trends.protocol import CollectorError, web_url
from web.author_relevance import (
    AUTO_STARS,
    MatchQuery,
    MerchantMatcher,
    Trend,
    keywords,
    topic_key,
)

TZ = ZoneInfo("Asia/Shanghai")
log = logging.getLogger(__name__)


class Profile(BaseModel):
    """One configuration per existing operating account, independent of its login."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(default=0, ge=0, strict=True)
    bindingGeneration: int = Field(default=0, ge=0, strict=True)
    accountType: Literal["", "personal", "business"] = ""
    homepage: str = Field(default="", max_length=2048)
    facts: str = Field(default="", max_length=4000)
    voice: str = Field(default="", max_length=2000)
    reference: str = Field(default="", max_length=2000)
    examples: str = Field(default="", max_length=16000)
    product: str = Field(default="", max_length=4000)
    poi: str = Field(default="", max_length=150)
    poiId: str = Field(default="", max_length=150)
    instruction: str = Field(default="", max_length=2000)
    wordLimit: int = Field(default=0, ge=0, le=20000)
    reviewer: str = Field(default="", max_length=120)
    keywords: str = Field(default="", max_length=300)
    media: list[str] = Field(default_factory=list, max_length=32)
    mediaTags: dict[str, str] = Field(default_factory=dict, max_length=32)
    rotate: bool = False
    enabled: bool = False
    monitor: bool = False
    reminders: bool = True
    interval: int = Field(default=1, ge=1, le=7)
    start: str = Field(default="08:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    publication: str = Field(default="18:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    span: Literal[1, 7] = 1

    @model_validator(mode="after")
    def valid(self):
        try:
            web_url(self.homepage, optional=True)
        except CollectorError as error:
            raise ValueError("请填写有效的 HTTP 或 HTTPS 账号主页链接") from error
        if self.enabled and not (self.facts or self.product or self.instruction):
            raise ValueError("请填写创作要求、店铺事实或商品信息")
        if self.monitor and not (keywords(self.keywords) or self.facts or self.product):
            raise ValueError("请填写热点关键词、店铺事实或商品资料")
        if any(not item or len(item) > 1024 for item in self.media):
            raise ValueError("素材路径无效")
        if any(
            path not in self.media or len(label) > 200
            for path, label in self.mediaTags.items()
        ):
            raise ValueError("请检查素材标签")
        return self


def _tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS author_statistics(
          account TEXT PRIMARY KEY REFERENCES account(id), generation INTEGER, selection TEXT, enabled INTEGER,
          next_check INTEGER DEFAULT 0,last_success INTEGER DEFAULT 0,note TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS author_profile(
          account TEXT PRIMARY KEY REFERENCES account(id), body TEXT NOT NULL, anchor TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS author_trend_source(
            lease TEXT PRIMARY KEY, platform TEXT NOT NULL, source_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS author_profile_history(
          account TEXT REFERENCES account(id), generation INTEGER, revision INTEGER, body TEXT NOT NULL,
          PRIMARY KEY(account,generation,revision));
        CREATE TABLE IF NOT EXISTS author_run_attempt(
          lease TEXT PRIMARY KEY, generation INTEGER NOT NULL, revision INTEGER NOT NULL,
          trend TEXT, manuscript TEXT, retryable INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS author_run(
          account TEXT REFERENCES account(id), day TEXT, subject TEXT, state TEXT, note TEXT,
          lease TEXT, started INTEGER, PRIMARY KEY(account, day, subject));
    """)


def _stored_profile(body):
    try:
        return Profile.model_validate_json(body)
    except ValueError:
        raise HTTPException(409, "当前账号的创作设置无法读取，请核对保存的资料") from None


def selected_generation(accounts, key, request, expected=None):
    account = accounts.get(key)
    if selected_account(accounts, request) != key:
        raise HTTPException(403, "请先选中当前经营账号")
    generation = account["bindingGeneration"]
    if expected is not None and generation != expected:
        raise HTTPException(409, "账号绑定已变化，请刷新后核对")
    return generation


def guard_scope(db, key, generation, selection=None, revision=None):
    if not db.execute("SELECT 1 FROM account WHERE id=? AND generation=?", (key, generation)).fetchone():
        raise HTTPException(409, "账号绑定已变化，已暂停本次操作")
    if selection is not None and not db.execute(
        "SELECT 1 FROM account_session WHERE handle=? AND account_id=?", (selection, key)
    ).fetchone():
        raise HTTPException(409, "账号选择已变化，请重新核对")
    if revision is not None:
        row = db.execute("SELECT body FROM author_profile WHERE account=?", (key,)).fetchone()
        profile = _stored_profile(row[0]) if row else Profile(bindingGeneration=generation)
        if profile.revision != revision or profile.bindingGeneration != generation:
            raise HTTPException(409, "创作设置已变化，请核对原请求")


def read_profile(accounts, account_id):
    """Load reusable style context without exposing credentials or private notes."""
    with accounts.db() as db:
        _tables(db)
        row = db.execute(
            "SELECT body FROM author_profile WHERE account=?", (account_id,)
        ).fetchone()
        generation = accounts._row(db, account_id)["generation"]
    profile = _stored_profile(row[0]) if row else Profile(bindingGeneration=generation)
    if profile.bindingGeneration != generation:
        # Preserve the prior configuration on disk. Never carry paid automation,
        # private examples or media into a replacement binding.
        profile = Profile(bindingGeneration=generation, revision=profile.revision)
    return profile.model_dump()


def _save(accounts, key, profile, today, selection=None):
    account = accounts.get(key)
    if account["platform"] not in PLATFORMS:
        raise HTTPException(422, "此账号暂不支持托管")
    with accounts.db() as db:
        _tables(db)
        db.execute("BEGIN IMMEDIATE")
        guard_scope(db, key, profile.bindingGeneration, selection)
        row = db.execute(
            "SELECT body,anchor FROM author_profile WHERE account=?", (key,)
        ).fetchone()
        old = _stored_profile(row[0]) if row else Profile()
        if old.revision != profile.revision:
            raise HTTPException(409, "另一窗口已修改配置，请刷新后核对")
        if row and old.bindingGeneration != profile.bindingGeneration:
            db.execute("INSERT INTO author_profile_history VALUES(?,?,?,?)",
                       (key, old.bindingGeneration, old.revision, row[0]))
        anchor = (
            row[1]
            if row
            and old.bindingGeneration == profile.bindingGeneration
            and old.enabled
            and profile.enabled
            and old.interval == profile.interval
            else today
        )
        updated = profile.model_copy(update={"revision": old.revision + 1})
        db.execute(
            "INSERT OR REPLACE INTO author_profile VALUES(?,?,?)",
            (key, updated.model_dump_json(), anchor),
        )
        return updated


def _history(accounts, key):
    with accounts.db() as db:
        _tables(db)
        return [
            dict(row)
            for row in db.execute(
                """SELECT r.day,r.subject,r.lease AS operationId,r.note,
                   CASE WHEN r.state='running' AND r.started<unixepoch()-1800 THEN 'unknown'
                        WHEN r.state='error' AND NOT coalesce(a.retryable,0) THEN 'unknown'
                        ELSE r.state END AS state,
                   a.generation AS bindingGeneration,a.revision AS profileRevision,
                   a.manuscript AS manuscriptId
                   FROM author_run r LEFT JOIN author_run_attempt a USING(lease)
                   WHERE r.account=? ORDER BY r.started DESC,r.rowid DESC LIMIT 30""",
                (key,),
            )
        ]


def _trend_history(db, key):
    rows = db.execute(
        """SELECT r.day,r.subject,s.platform,s.source_id FROM author_run r
        LEFT JOIN author_trend_source s USING(lease)
        LEFT JOIN author_run_attempt a USING(lease)
        WHERE r.account=? AND r.subject!='日常' AND NOT (r.state='error' AND coalesce(a.retryable,0)=1)""",
        (key,),
    )
    days, titles, ids = set(), set(), set()
    for day, subject, platform, source_id in rows:
        days.add(day)
        titles.add(topic_key(subject))
        if source_id:
            ids.add((platform, source_id))
    return days, titles, ids


def _seen_trends(accounts, key, web):
    from easel.manuscripts import Manuscripts

    with accounts.db() as db:
        _tables(db)
        days, titles, ids = _trend_history(db, key)
    # Manual selection stays unrestricted. Existing hand-written drafts should
    # still prevent unattended rewrites of that exact topic on the same account.
    web._require_restored_outputs()
    for item in Manuscripts(web.OUTPUTS_DIR).list():
        meta = item.get("metadata") or {}
        trend = meta.get("trend")
        if meta.get("accountId") != key or not isinstance(trend, dict):
            continue
        if isinstance(trend.get("title"), str) and trend["title"].strip():
            titles.add(topic_key(trend["title"]))
        source = trend.get("platform") or trend.get("source")
        if isinstance(source, str) and isinstance(trend.get("id"), str) and trend["id"]:
            ids.add((source, trend["id"]))
    return days, titles, ids


def _claim(accounts, key, day, subject, retry, trend=None, *, generation=0, revision=None, selection=None):
    """A unique day survives restarts and overlapping seven-day windows."""
    lease = uuid4().hex
    with accounts.db() as db:
        _tables(db)
        db.execute("BEGIN IMMEDIATE")
        guard_scope(db, key, generation, selection, revision)
        if trend:
            days, titles, ids = _trend_history(db, key)
            if (
                day in days
                or topic_key(subject) in titles
                or (trend["platform"], trend["id"]) in ids
                or subject == "日常"
            ):
                return None
        row = db.execute(
            """
            INSERT INTO author_run VALUES(?,?,?,'running','',?,unixepoch())
            ON CONFLICT(account,day,subject) DO UPDATE SET
              state='running', note='', lease=excluded.lease, started=unixepoch()
            WHERE state='error' AND ? AND EXISTS (
                SELECT 1 FROM author_run_attempt a WHERE a.lease=author_run.lease AND a.retryable=1 AND a.generation=?
            )
            RETURNING lease
        """,
            (key, day, subject, lease, retry, generation),
        ).fetchone()
        if row:
            db.execute("INSERT INTO author_run_attempt(lease,generation,revision,trend) VALUES(?,?,?,?)",
                       (lease, generation, revision or 0, json.dumps(trend, ensure_ascii=False)))
        if trend and row:
            db.execute(
                "INSERT INTO author_trend_source VALUES(?,?,?)",
                (lease, trend["platform"], trend["id"]),
            )
        return row[0] if row else None


def _finish(accounts, lease, state, note, *, retryable=False):
    with accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        updated = db.execute(
            "UPDATE author_run SET state=?,note=? WHERE lease=? AND state!='done'", (state, note, lease)
        )
        if updated.rowcount:
            db.execute("UPDATE author_run_attempt SET retryable=? WHERE lease=?", (retryable, lease))


def _store(web, accounts, data, lease, selection):
    from web.manuscripts import Original, ManuscriptAPI

    api = ManuscriptAPI(web)
    meta = data["metadata"]
    with api._store() as store, store.media_lock(), accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        guard_scope(db, meta["accountId"], meta["bindingGeneration"], selection, meta["profileRevision"])
        row = db.execute("SELECT state FROM author_run WHERE account=? AND lease=?",
                         (meta["accountId"], lease)).fetchone()
        if not row:
            raise HTTPException(409, "原托管任务已变化")
        from web.manuscript_generation import for_original

        original = api._content(Original(**{k: v for k, v in data.items() if k != "generationContract"}))
        if data.get("generationContract"):
            for_original(web, original, meta["platform"], meta["accountId"], snapshot=data["generationContract"])
        saved = store.create(original)
        if saved["metadata"].get("operationId") != lease:
            raise HTTPException(409, "已有其他托管稿件，请核对原记录")
        db.execute("UPDATE author_run SET state='done',note=? WHERE lease=?", (saved["title"], lease))
        db.execute("UPDATE author_run_attempt SET manuscript=?,retryable=0 WHERE lease=?", (saved["id"], lease))
        return saved["id"]


class StatsOptions(BaseModel):
    enabled: StrictBool
    generation: int = Field(ge=0)


class MediaQuery(BaseModel):
    topic: str = Field(max_length=12000)


def _media_pool(web, config):
    if not config.rotate or not config.media:
        return config
    from web.author_images import filter_media

    selected = filter_media(web.OUTPUTS_DIR, config.media)
    if not selected:
        raise HTTPException(
            422,
            "自动选图未找到可用素材，请检查图片清晰度、尺寸和二维码检测结果，或改为手选",
        )
    return config.model_copy(update={"media": selected})


def select_media(config, topic, day):
    """Score only the operator-selected pool. Ties rotate deterministically by date."""
    import unicodedata

    def phrases(text):
        text = unicodedata.normalize("NFKC", text).casefold()
        parts = re.findall(r"[a-z0-9]+|[一-鿿]+", text)
        return {term for term in parts if len(term) > 1} | {
            term[i : i + 2]
            for term in parts
            if "一" <= term[0] <= "鿿"
            for i in range(len(term) - 1)
        }

    media = config.media
    if not media or not config.rotate:
        return media
    start = datetime.fromisoformat(day).toordinal() % len(media)
    words = phrases(
        topic + " " + config.instruction + " " + config.product + " " + config.keywords
    )

    def rank(path):
        name = path.rsplit(".", 1)[0]
        return len(phrases(name + " " + config.mediaTags.get(path, "")) & words)

    return sorted(media[start:] + media[:start], key=rank, reverse=True)[:3]


def _authorized_binding(web, accounts, key, generation):
    binding = accounts.resolve(key, generation, "collect")
    if binding.mode != "authentication":
        raise HTTPException(409, "仅真实授权账号允许定时采集，模拟账号可手动读取快照")
    web._bound_analytics_identity(binding)
    return binding


def _stats_status(accounts, key):
    with accounts.db() as db:
        _tables(db)
        row = db.execute(
            "SELECT enabled, note, last_success AS lastSuccess FROM author_statistics WHERE account=?",
            (key,),
        ).fetchone()
    return {
        "enabled": bool(row and row[0]),
        "note": row[1] if row else "",
        "lastSuccess": row[2] if row else 0,
    }


def _configure_stats(web, accounts, key, request, options):
    if selected_account(accounts, request) != key:
        raise HTTPException(403, "请在账号管理中选中当前账号后重试")
    if options.enabled:
        _authorized_binding(web, accounts, key, options.generation)
    with accounts.db() as db:
        _tables(db)
        db.execute("BEGIN IMMEDIATE")
        scope = token_digest(request)
        if not db.execute(
            "SELECT 1 FROM account_session WHERE handle=? AND account_id=?",
            (scope, key),
        ).fetchone():
            raise HTTPException(409, "账号选择已变更，请重新核对")
        db.execute(
            """
            INSERT INTO author_statistics(account,generation,selection,enabled) VALUES(?,?,?,?)
            ON CONFLICT(account) DO UPDATE SET enabled=excluded.enabled,generation=excluded.generation,
              selection=excluded.selection,note='',next_check=CASE WHEN excluded.generation=generation
              THEN last_success+86400 ELSE 0 END,
              last_success=CASE WHEN excluded.generation=generation THEN last_success ELSE 0 END
        """,
            (key, options.generation, scope, options.enabled),
        )
    return _stats_status(accounts, key)


def _due_stats(accounts, now):
    if not (accounts.root / "accounts.sqlite3").is_file():
        return []
    with accounts.db() as db:
        _tables(db)
        rows = db.execute(
            """UPDATE author_statistics SET next_check=?
            WHERE enabled=1 AND next_check<=? RETURNING account,generation,selection""",
            (now + 86400, now),
        )
        return [tuple(row) for row in rows]


def _selected_scope(accounts, entry):
    with accounts.db() as db:
        row = db.execute(
            """SELECT s.account FROM author_statistics s JOIN account_session a
                 ON a.handle=s.selection AND a.account_id=s.account
                 WHERE s.account=? AND s.generation=? AND s.selection=? AND s.enabled=1""",
            entry,
        ).fetchone()
        return row[0] if row else None


async def _collect_due(web, accounts, now):
    from easel.scoped_analytics import record_snapshot

    for entry in await asyncio.to_thread(_due_stats, accounts, now):
        key, generation, _ = entry
        try:
            await asyncio.to_thread(require_dispatch, accounts.root)
            if await asyncio.to_thread(_selected_scope, accounts, entry) != key:
                raise HTTPException(409, "账号选择已变化，定时采集已暂停，请重新启用")
            binding = await asyncio.to_thread(
                _authorized_binding, web, accounts, key, generation
            )
            snap = await web._collect_bound_analytics(binding)
            await asyncio.to_thread(
                record_snapshot,
                accounts,
                lambda e: _selected_scope(accounts, e),
                entry,
                binding,
                snap,
                "绑定账号平台采集",
            )
            note = ""
        except Exception as error:
            note = (
                str(error.detail)[:150]
                if isinstance(error, HTTPException)
                and error.status_code in (403, 409, 423)
                else "采集失败，已暂停。请在账号管理中核对登录与授权。"
            )

        def finish():
            with accounts.db() as db:
                db.execute(
                    """UPDATE author_statistics SET enabled=?,note=?,
                  last_success=CASE WHEN ? THEN last_success ELSE ? END
                  WHERE account=? AND generation=? AND selection=? AND enabled=1""",
                    (not note, note, bool(note), now, *entry),
                )

        await asyncio.to_thread(finish)


async def _generate(account, config, day, subject, accounts, **tracking):
    from web.manuscript_adapt import AdaptRequest, adapt_manuscript

    platform = account["platform"]
    topic = (
        subject
        if subject != "日常"
        else config.instruction or config.product or config.facts
    )
    brief = f"请为{day}创作一篇独立成稿，选题为{topic}。只依据以下事实，不编造经历、活动或数据。"
    brief += f"\n商家资料：{config.facts}\n商品：{config.product}\n创作要求：{config.instruction}"
    media = select_media(config, topic, day)
    result = await adapt_manuscript(
        AdaptRequest(
            title=topic[:80],
            body=brief,
            platform=platform,
            accountId=account["accountId"],
            mode="rewrite",
            style=f"正文控制在{config.wordLimit}字以内" if config.wordLimit else "",
            format=DEFAULT_FORMAT[platform],
            media=media,
        ),
        accounts,
        **tracking,
    )
    return {
        "title": result["title"],
        "body": result["body"],
        "media": result.get("media", media),
        "tags": result.get("tags", ""),
        **({"generationContract": result["generationContract"]} if result.get("generationContract") else {}),
    }


def _operation(accounts, lease, account, config, day, subject, trend):
    scope = dict(manuscriptId="", accountId=account["accountId"], platform=account["platform"],
                 bindingGeneration=account["bindingGeneration"], profileRevision=config.revision,
                 day=day, subject=subject)
    payload = {"scope": scope, "profile": config.model_dump(), "trend": trend}
    return Adaptation(accounts, "author-" + lease, scope, payload)


def _commit(web, accounts, account, config, day, subject, trend, lease, selection, result):
    from web.output_access import require_author_media

    verify_restore_anchor(accounts.root)
    require_author_media(web, account, result.get("media", []))
    key = account["accountId"]
    result = dict(result)
    tags = result.pop("tags", "")
    warnings = [
        f"托管账号 {account['displayName']}，建议于 {day} {config.publication} 手动发布。"
    ]
    if config.reviewer:
        warnings.append(f"审核负责人：{config.reviewer}")
    if config.poi:
        warnings.append(f"请在官方后台核对地点及挂载权限：{config.poi}")
    if config.poiId:
        warnings.append(f"请核对地点 POI 编号：{config.poiId}")
    if config.product:
        warnings.append("商品资料仅用于创作，尚未在平台挂载商品。")
    data = dict(
        result,
        source="ops",
        sourceId=f"{key}:{day}:{'daily' if subject == '日常' else 'trend'}",
        sourceVersion="1",
        metadata={
            "accountId": key,
            "bindingGeneration": account["bindingGeneration"],
            "profileRevision": config.revision,
            "operationId": lease,
            "platform": account["platform"],
            "date": day,
            "time": config.publication,
            "poi": config.poi,
            "poiId": config.poiId,
            "reviewer": config.reviewer,
            "topic": subject,
            "tags": tags,
            "warnings": warnings,
        },
    )
    if trend:
        data["metadata"]["trend"] = trend
        warnings.append(
            f"热点匹配 {trend['stars']} 星。{'。'.join(trend['reasons'])}。请核对来源与时间。"
        )
    return _store(web, accounts, data, lease, selection)


def _recover(web, accounts, key, lease, generation, selection):
    """Look up one admitted attempt. This path has no access to a writer or a model."""
    account = accounts.get(key)
    config = Profile.model_validate(read_profile(accounts, key))
    with accounts.db() as db:
        guard_scope(db, key, generation, selection, config.revision)
        row = db.execute("""SELECT r.day,r.subject,a.* FROM author_run r
            JOIN author_run_attempt a USING(lease) WHERE r.account=? AND r.lease=?""",
            (key, lease)).fetchone()
        if not row:
            raise HTTPException(404, "没有可查回的原托管请求")
        if row["generation"] != generation:
            raise HTTPException(409, "原请求的账号绑定已变化，已保留历史记录")
        if row["manuscript"]:
            return row["manuscript"]
        if row["revision"] != config.revision:
            raise HTTPException(409, "创作配置已变化，原结果保留在原操作中")
    day, subject, trend = row["day"], row["subject"], json.loads(row["trend"])
    operation = _operation(accounts, lease, account, config, day, subject, trend)
    result = operation.recover(lookup=True)
    return _commit(web, accounts, account, config, day, subject, trend, lease, selection, result)


def _failed_attempt(accounts, lease, operation, error):
    # Admission is persisted before sending anything to the model. Only a
    # verified absence of admission or a definite rejection permits a new attempt.
    pending = isinstance(error, (asyncio.CancelledError, TimeoutError)) or (
        isinstance(error, HTTPException) and error.status_code == 504
    )
    try:
        result = operation.recover()
    except HTTPException as exc:
        if exc.status_code == 422:
            _finish(accounts, lease, "error", "模型回复未通过校验，请调整要求后重试", retryable=True)
            return
        pending = True
    else:
        pending = pending or result is not None
    if pending:
        _finish(accounts, lease, "unknown", "请查回原请求，已暂停重复生成")
    else:
        message = "未向模型提交，请检查写作模型、素材和配置"
        if isinstance(error, HTTPException) and error.status_code in (400, 409, 422):
            message = str(error.detail)[:180]
        _finish(accounts, lease, "error", message, retryable=True)


async def _draft(
    web, accounts, account, config, day, subject="日常", retry=False, trend=None, selection=None
):
    key, generation = account["accountId"], account["bindingGeneration"]
    lease = await asyncio.to_thread(_claim, accounts, key, day, subject, retry, trend,
                                    generation=generation, revision=config.revision, selection=selection)
    if not lease:
        if retry:
            with accounts.db() as db:
                prior = db.execute("""SELECT lease FROM author_run WHERE account=? AND day=? AND subject=?
                                   AND state!='done'""", (key, day, subject)).fetchone()
            if prior:
                try:
                    await asyncio.to_thread(_recover, web, accounts, key, prior[0], generation, selection)
                except HTTPException as error:
                    if error.status_code not in (404, 409, 422):
                        raise
        return
    operation = _operation(accounts, lease, account, config, day, subject, trend)

    def guard():
        from web.output_access import require_author_media

        require_dispatch(accounts.root)
        with accounts.db() as db:
            guard_scope(db, key, generation, selection, config.revision)
        require_author_media(web, account, config.media)

    try:
        await asyncio.to_thread(guard)
        result = await asyncio.to_thread(operation.recover)
        if result is None:
            async with asyncio.timeout(600):
                pool = await asyncio.to_thread(_media_pool, web, config)
                await asyncio.to_thread(guard)
                result = await _generate(account, pool, day, subject, accounts, operation=operation, guard=guard)
        await asyncio.to_thread(_commit, web, accounts, account, config, day, subject, trend, lease, selection, result)
    except asyncio.CancelledError as error:
        await asyncio.to_thread(_failed_attempt, accounts, lease, operation, error)
        raise
    except Exception as error:
        await asyncio.to_thread(_failed_attempt, accounts, lease, operation, error)


def _matches(config, items, history, override=None):
    _, titles, ids = history
    matcher = MerchantMatcher(config, override)
    rows = [
        matcher.score(
            item,
            duplicate=topic_key(item.title) in titles
            or (item.platform, item.id) in ids,
        )
        for item in items
    ]
    # Preserve input order for the UI, but choose fresh, stronger observations first.
    batch_titles, batch_ids = set(), set()
    for row in sorted(rows, key=lambda r: (r["stale"], -r["stars"])):
        name, source = topic_key(row["title"]), (row["platform"], row["id"])
        if (name in batch_titles or (source[1] and source in batch_ids)) and not row[
            "duplicate"
        ]:
            row.update(duplicate=True, eligible=False)
            row["reasons"].append("本批榜单已有相同热点，可手动选择其他来源")
        if name:
            batch_titles.add(name)
        if source[1]:
            batch_ids.add(source)
    return rows


def _matching_topic(registry, config, history):
    (sources, env, _), service = registry()
    candidates = []
    for source in sources:
        if source.default and not source.local_only:
            group = service.get(source, env, 15)
            if group.get("status") != "fresh" or group.get("stale"):
                continue
            for item in group["items"]:
                if item["title"] == "日常":
                    continue
                candidates.append(
                    Trend.model_validate(
                        {**item, "platform": str(source.id), "id": item.get("id", "")}
                    )
                )
    matches = _matches(config, candidates, history)
    # Scores are comparable across providers, raw heat units are not.
    return max(
        (m for m in matches if m["eligible"]), key=lambda m: m["stars"], default=None
    )


def _profiles(accounts):
    if not (accounts.root / "accounts.sqlite3").is_file():
        return []
    with accounts.db() as db:
        _tables(db)
        profiles = []
        for key, body, anchor, generation in db.execute(
            "SELECT p.account,p.body,p.anchor,a.generation FROM author_profile p JOIN account a ON p.account=a.id"
        ):
            try:
                saved = _stored_profile(body)
                if generation == saved.bindingGeneration:
                    profiles.append((key, saved, datetime.fromisoformat(anchor).date()))
            except (HTTPException, ValueError, TypeError):
                log.warning("创作资料或起始日期无法读取，本次跳过该账号")
        return profiles


async def _run(web, accounts, key, count, today, *, automatic=False, registry=None,
               selection=None, generation=None, revision=None):
    account = await asyncio.to_thread(accounts.get, key)
    config = Profile.model_validate(
        await asyncio.to_thread(read_profile, accounts, key)
    )
    if (config.bindingGeneration != account["bindingGeneration"]
            or generation is not None and generation != account["bindingGeneration"]
            or revision is not None and revision != config.revision):
        return
    if config.enabled or not automatic:
        for offset in range(0, count, config.interval):
            if (await asyncio.to_thread(read_profile, accounts, key))[
                "revision"
            ] != config.revision:
                break
            await _draft(
                web,
                accounts,
                account,
                config,
                (today + timedelta(days=offset)).isoformat(),
                retry=not automatic, selection=selection,
            )
    if automatic and config.monitor and registry:
        history = await asyncio.to_thread(_seen_trends, accounts, key, web)
        if today.isoformat() not in history[0]:
            trend = await asyncio.to_thread(_matching_topic, registry, config, history)
            if trend:
                await _draft(
                    web,
                    accounts,
                    account,
                    config,
                    today.isoformat(),
                    trend["title"],
                    trend=trend,
                )


async def _tick(web, accounts, registry, now):
    await asyncio.to_thread(verify_restore_anchor, accounts.root)
    await _collect_due(web, accounts, int(now.timestamp()))
    for key, config, anchor in await asyncio.to_thread(_profiles, accounts):
        due = (
            config.enabled
            and now.date() >= anchor
            and (now.date() - anchor).days % config.interval == 0
        )
        if now.strftime("%H:%M") >= config.start and (due or config.monitor):
            try:
                await _run(
                    web,
                    accounts,
                    key,
                    config.span if due else 0,
                    now.date(),
                    automatic=True,
                    registry=registry, generation=config.bindingGeneration, revision=config.revision,
                )
            except Exception:
                log.exception("账号托管任务检查失败，将再次检查")


async def _schedule(web, accounts, registry):
    while True:
        try:
            if not offline_enabled():
                await _tick(web, accounts, registry, datetime.now(TZ))
        except Exception:
            log.exception("托管任务检查失败，将再次检查")
        await asyncio.sleep(300)


def routes(accounts, registry=None, web=None):
    """Expose local profiles and explicitly requested, draft-only generation."""
    tasks = {}

    def finished(key, task):
        tasks.pop(key, None)
        if not task.cancelled() and task.exception():
            log.error("手动生成任务中断，请核对本机存储。", exc_info=task.exception())

    @asynccontextmanager
    async def lifespan(_app):
        monitor = asyncio.create_task(_schedule(web, accounts, registry))
        try:
            yield
        finally:
            pending = [monitor, *tasks.values()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    router = APIRouter(prefix="/api/author-operations", lifespan=lifespan)

    @router.get("/{account_id}")
    def get(account_id: UUID, request: Request, bindingGeneration: int | None = None):
        key = str(account_id)
        generation = selected_generation(accounts, key, request, bindingGeneration)
        result = {
            "profile": read_profile(accounts, key),
            "stats": _stats_status(accounts, key),
            "runs": _history(accounts, key),
            "busy": key in tasks,
        }
        with accounts.db() as db:
            guard_scope(db, key, generation, token_digest(request))
            row = db.execute("SELECT body FROM author_profile WHERE account=?", (key,)).fetchone()
            result["profilePaused"] = bool(row and _stored_profile(row[0]).bindingGeneration != generation)
        return result

    @router.put("/{account_id}/statistics")
    def stats(account_id: UUID, request: Request, options: StatsOptions):
        return _configure_stats(web, accounts, str(account_id), request, options)

    @router.post("/{account_id}/match-trends")
    def match_trends(account_id: UUID, query: MatchQuery, request: Request, bindingGeneration: int = 0):
        key = str(account_id)
        selected_generation(accounts, key, request, bindingGeneration)
        config = Profile.model_validate(read_profile(accounts, key))
        matches = _matches(
            config, query.items, _seen_trends(accounts, key, web), query.keywords
        )
        selected_generation(accounts, key, request, bindingGeneration)
        return {"threshold": AUTO_STARS, "items": matches}

    @router.get("/{account_id}/voice-samples")
    def voice_samples(account_id: UUID, request: Request, bindingGeneration: int, revision: int,
                      manuscriptId: str | None = None):
        """List titles only. Fetch the immutable original again when it is selected."""
        from web.manuscripts import ManuscriptAPI

        key = str(account_id)
        selected_generation(accounts, key, request, bindingGeneration)
        profile = read_profile(accounts, key)
        if profile["revision"] != revision or profile["bindingGeneration"] != bindingGeneration:
            raise HTTPException(409, "账号创作配置已变化，请重新核对")
        rows = []
        for item in ManuscriptAPI(web).list_manuscripts(request)["items"]:
            if (manuscriptId and item["id"] != manuscriptId) or item.get("sourceBlock"):
                continue
            meta = item.get("metadata") or {}
            owner = item.get("creationReceipt") or meta
            if owner.get("accountId") and (owner["accountId"] != key
                    or owner.get("bindingGeneration", 0) != bindingGeneration):
                continue
            if any(v.get("accountId") and (v["accountId"] != key or
                   v.get("editorialGeneration", v.get("publishTargetGeneration", 0)) != bindingGeneration)
                   for v in item["variants"]):
                continue
            row = {"id": item["id"], "title": item["title"] or item["body"][:40]}
            if manuscriptId:
                row.update(title=item["title"], body=item["body"])
            rows.append(row)
        with accounts.db() as db:
            guard_scope(db, key, bindingGeneration, token_digest(request), revision)
        if manuscriptId and not rows:
            raise HTTPException(404, "范文已不可用，请重新选择")
        return {"items": rows}

    @router.post("/{account_id}/select-media")
    def preview_media(account_id: UUID, query: MediaQuery, request: Request, bindingGeneration: int = 0):
        key = str(account_id)
        selected_generation(accounts, key, request, bindingGeneration)
        from web.output_access import require_export_media

        config = Profile.model_validate(read_profile(accounts, key))
        require_export_media(web, request, config.media, package_account=key)
        result = {
            "media": select_media(
                _media_pool(web, config),
                query.topic,
                datetime.now(TZ).date().isoformat(),
            )
        }

        selected_generation(accounts, key, request, bindingGeneration)
        return result

    @router.put("/{account_id}")
    def save(account_id: UUID, profile: Profile, request: Request):
        selected_generation(accounts, str(account_id), request, profile.bindingGeneration)
        if profile.media:
            from easel.manual_publish import resolve_media
            from web.output_access import require_export_media

            try:
                resolve_media(web.OUTPUTS_DIR, profile.media)
                require_export_media(web, request, profile.media, package_account=str(account_id))
            except (OSError, ValueError) as ex:
                raise HTTPException(422, "请检查所选内容库素材") from ex
        return _save(
            accounts, str(account_id), profile, datetime.now(TZ).date().isoformat(), token_digest(request)
        )

    @router.post("/{account_id}/runs/{lease}/recover")
    def recover(account_id: UUID, lease: str, request: Request, bindingGeneration: int):
        key = str(account_id)
        selected_generation(accounts, key, request, bindingGeneration)
        saved = _recover(web, accounts, key, lease, bindingGeneration, token_digest(request))
        return {"operationId": lease, "manuscriptId": saved}

    @router.post("/{account_id}/generate")
    async def generate(account_id: UUID, request: Request, days: Literal["1", "7"] = "1",
                       bindingGeneration: int = 0, revision: int | None = None):
        key = str(account_id)
        await asyncio.to_thread(selected_generation, accounts, key, request, bindingGeneration)
        profile = await asyncio.to_thread(read_profile, accounts, key)
        if not (profile["instruction"] or profile["facts"] or profile["product"]):
            raise HTTPException(422, "请先填写并保存创作要求、店铺事实或商品信息")
        if revision != profile["revision"] or profile["bindingGeneration"] != bindingGeneration:
            raise HTTPException(409, "创作设置或账号绑定已变更，请刷新后核对")
        if key in tasks:
            raise HTTPException(409, "该账号正在生成，请稍后查看记录")
        task = asyncio.create_task(
            _run(web, accounts, key, int(days), datetime.now(TZ).date(),
                 selection=token_digest(request), generation=bindingGeneration, revision=revision)
        )
        tasks[key] = task
        task.add_done_callback(lambda completed: finished(key, completed))
        return {"accepted": True}

    return router
