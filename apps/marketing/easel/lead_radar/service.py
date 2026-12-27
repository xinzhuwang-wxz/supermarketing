"""Single-worker marketing Web service. SQLite contains local review records only."""

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException

from . import matching
from .provider import MAX_REQUESTS
from .source import (
    SnapshotSource,
    SnapshotUnavailable,
    post_url,
    profile_identity,
    profile_url,
    share_link,
)

DAY = 86400
BROWSER_CONTINUATION_SECONDS = 120
PRIVATE_CONTACT = re.compile(
    r"(?<![0-9])(?:1[3-9][0-9]{9}|(?:[0-9]{1,3}\.){3}[0-9]{1,3})(?![0-9])"
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_route (platform TEXT PRIMARY KEY, selection TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, rules TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, account TEXT,
 enabled INTEGER DEFAULT 1, status TEXT DEFAULT 'pending', detail TEXT DEFAULT '尚未检查',
 checked REAL, success REAL, UNIQUE(platform,account));
CREATE TABLE IF NOT EXISTS seen (uid TEXT PRIMARY KEY, owner INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
 until REAL, rule TEXT);
CREATE TABLE IF NOT EXISTS leads (uid TEXT PRIMARY KEY REFERENCES seen(uid) ON DELETE CASCADE,
 created REAL, payload TEXT);
CREATE TABLE IF NOT EXISTS provider_state (
 owner INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS account_display (
 owner INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 label TEXT, profile_link TEXT, new_leads INTEGER);
CREATE TABLE IF NOT EXISTS work_targets (
 owner INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 post_id TEXT NOT NULL, title TEXT, author TEXT);
CREATE TABLE IF NOT EXISTS comment_keys (
 identity TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES seen(uid) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS lead_targets (
 uid TEXT REFERENCES seen(uid) ON DELETE CASCADE,
 owner INTEGER REFERENCES accounts(id) ON DELETE CASCADE, PRIMARY KEY(uid, owner));
"""


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


class Radar:
    def __init__(self, path, source, clock=lambda: datetime.now(timezone.utc)):
        self.path, self.source, self.clock = path, source, clock
        self.lock = asyncio.Lock()
        self.scopes = None
        self.workspace = "local"

    def for_account(self, account_id, generation=None):
        if self.scopes:
            return self.scopes.for_account(account_id, generation)
        if account_id:
            raise HTTPException(409, "此雷达没有启用经营账号分区")
        return self

    def collectors(self, db):
        if not self.scopes:
            return {}
        pins = {row[0]: json.loads(row[1]) for row in db.execute("SELECT platform,selection FROM collection_route")}
        result = {}
        for platform in ("douyin", "xiaohongshu"):
            choice = self.scopes.route(self, platform)
            pin = pins.get(platform)
            result[platform] = {"choice": choice, "pinned": pin, "confirmed": (
                choice["role"] != "blocked" and (pin == choice or not pin and choice["role"] == "legacy")
            )}
        return result

    def pin(self, db, scope, platform=None):
        for name, route in scope.get("collectors", {}).items():
            if platform and (platform != name or route["pinned"]):
                continue
            choice = route["choice"]
            if choice["role"] != "blocked":
                db.execute("INSERT OR REPLACE INTO collection_route VALUES(?,?)",
                           (name, json.dumps(choice, ensure_ascii=False)))

    @contextmanager
    def db(self):
        if self.scopes:
            self.scopes.check_owner(self)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.executescript(SCHEMA)
            yield db

    @staticmethod
    def read_rules(db):
        row = db.execute("SELECT rules FROM settings WHERE id=1").fetchone()
        return matching.Rules.model_validate_json(row[0]) if row else matching.Rules()

    def rules(self):
        with self.db() as db:
            return self.read_rules(db)

    def billing_scope(self, db, rules):
        # Changing a target, its enabled state, or the effective limits invalidates the displayed quote.
        targets = [tuple(row) for row in db.execute("""
            SELECT a.id,a.platform,a.account,a.enabled,w.post_id
            FROM accounts a LEFT JOIN work_targets w ON w.owner=a.id ORDER BY a.id
        """)]
        routes = self.collectors(db)
        return {
            "scope_revision": digest(self.workspace, rules.model_dump(), targets, MAX_REQUESTS, routes),
            "workspace": self.workspace,
            "collectors": routes,
            "enabled_authors": sum(1 for row in targets if row[3] and not row[4]),
            "request_limit": MAX_REQUESTS,
            "interval": rules.interval,
        }

    @staticmethod
    def authorize(scope, consent, action, *, paid):
        revision, approved = consent
        if revision and revision != scope["scope_revision"]:
            raise HTTPException(409, "评论来源、规则或监控对象已变化，请刷新并重新核对费用")
        if paid and (not revision or approved != action):
            raise HTTPException(409, "当前使用 JustOneAPI 付费来源，请刷新后确认本次读取范围和费用")

    def cleanup(self, rules):
        now = self.clock().timestamp()
        with self.db() as db:
            db.execute(
                "DELETE FROM leads WHERE created<=?", (now - rules.retention * DAY,)
            )
            db.execute(
                "DELETE FROM seen WHERE until<? AND uid NOT IN (SELECT uid FROM leads)",
                (now,),
            )

    def overview(self):
        rules = self.rules()
        self.cleanup(rules)
        with self.db() as db:
            db.execute("BEGIN")
            rules = self.read_rules(db)
            return {
                **self.billing_scope(db, rules),
                "accounts": [
                    dict(
                        r,
                        kind="work" if r["post_id"] else "author",
                        url=r["profile_link"]
                        or profile_url(r["platform"], r["account"]),
                    )
                    for r in db.execute(
                        """SELECT a.*,d.label,d.profile_link,d.new_leads,w.post_id,
                            w.title AS work_title,w.author AS work_author
                           FROM accounts a LEFT JOIN account_display d ON d.owner=a.id
                           LEFT JOIN work_targets w ON w.owner=a.id ORDER BY a.platform,a.id"""
                    )
                ],
                "leads": [
                    dict(
                        json.loads(r["payload"]),
                        uid=r["uid"],
                        detected=r["created"],
                        account=r["account"],
                        target_kind="work" if r["post_id"] else "author",
                    )
                    for r in db.execute(
                        """SELECT l.uid,l.payload,l.created,a.account,w.post_id
                           FROM leads l JOIN seen s ON s.uid=l.uid
                           JOIN accounts a ON a.id=s.owner
                           LEFT JOIN work_targets w ON w.owner=a.id
                           ORDER BY l.created DESC,l.rowid DESC"""
                    )
                ],
                "busy": self.lock.locked(),
                "source_mode": rules.source_mode,
                "rules_configured": rules.configured(),
                "automatic": rules.automatic,
                "post_days": rules.post_days,
                "comment_days": rules.comment_days,
            }

    def source_availability(self):
        if isinstance(self.source, SnapshotSource):
            return {
                "snapshot": self.source.directory is not None,
                "justoneapi": False,
                "request_limit": 0,
            }
        return self.source.availability()

    def writable(self):
        if self.lock.locked():
            raise HTTPException(409, "正在检查，请稍后重试")

    def cleanup_older_comments(self, days, *, remove=False):
        if remove:
            self.writable()
        cutoff = self.clock().timestamp() - days * DAY
        criterion = (
            "json_type(payload,'$.published') IN ('integer','real') "
            "AND json_extract(payload,'$.published')<=?"
        )
        with self.db() as db:
            if not remove:
                return db.execute(
                    f"SELECT COUNT(*) FROM leads WHERE {criterion}", (cutoff,)
                ).fetchone()[0]
            db.execute(
                f"""UPDATE seen SET rule='keep', until=MAX(until, (
                        SELECT json_extract(payload,'$.published') FROM leads WHERE leads.uid=seen.uid
                    )+?) WHERE uid IN (SELECT uid FROM leads WHERE {criterion})""",
                (90 * DAY, cutoff),
            )
            return db.execute(
                f"DELETE FROM leads WHERE {criterion}", (cutoff,)
            ).rowcount

    async def scan(self, account_id, *, due=False, consent=("", "")):
        self.writable()
        async with self.lock:
            with self.db() as db:
                db.execute("BEGIN")
                rules = self.read_rules(db)
                a = db.execute(
                    """SELECT a.*,d.profile_link,w.post_id FROM accounts a
                       LEFT JOIN account_display d ON d.owner=a.id
                       LEFT JOIN work_targets w ON w.owner=a.id WHERE a.id=?""",
                    (account_id,),
                ).fetchone()
                scope = self.billing_scope(db, rules)
                if a and not due:
                    self.authorize(scope, consent, f"scan:{account_id}",
                                   paid=rules.source_mode == "justoneapi" and not a["post_id"])
                saved = db.execute(
                    "SELECT payload FROM provider_state WHERE owner=?", (account_id,)
                ).fetchone()
            if a is None:
                raise HTTPException(404, "监控账号不存在")
            if not a["enabled"]:
                raise HTTPException(409, "账号已暂停")
            now = self.clock()
            windows = [rules.post_days, rules.comment_days]
            mode = rules.source_mode
            previous = json.loads(saved[0]) if saved else {}
            if previous.get("windows") != windows or previous.get("mode", mode) != mode:
                previous = {}
            route = scope["collectors"].get(a["platform"])
            if (route and mode in ("login", "auto", "public")
                    and (previous.get("collector") or previous.get("login_offset"))
                    and previous.get("collector") != route["pinned"]):
                previous = {}
            interval = rules.interval * 60
            if (
                mode in ("auto", "public", "login")
                and previous.get("next_browser_batch")
                and a["status"] == "partial"
            ):
                interval = min(interval, BROWSER_CONTINUATION_SECONDS)
            if due and (
                not rules.automatic
                or not rules.configured()
                or a["checked"] is not None
                and now.timestamp() - a["checked"] < interval
            ):
                return
            checkpoint = None
            new_leads = None
            work = None
            try:
                if not rules.configured():
                    raise SnapshotUnavailable("blocked", "请先在设置中配置匹配规则")
                identity = (a["platform"], a["account"], now)
                if a["post_id"]:
                    work_reader = getattr(self.source, "read_work", None)
                    if work_reader is None:
                        raise SnapshotUnavailable("blocked", "当前实例无法读取公开作品")
                    snap = await work_reader(
                        a["platform"], a["profile_link"], a["post_id"], now
                    )
                    next_state = {}
                elif isinstance(self.source, SnapshotSource):
                    snap = self.source.read(*identity)
                    next_state = {}
                else:
                    snap, next_state = await self.source.read(
                        *identity, rules, previous, account_link=a["profile_link"],
                        **({"radar": self, "route": route} if self.scopes else {}),
                    )
                if snap.platform != a["platform"] or snap.account != (a["post_id"] or a["account"]):
                    raise SnapshotUnavailable("failure", "返回内容与监控对象不符，请核对来源")
                if a["post_id"]:
                    if len(snap.posts) != 1 or snap.posts[0].id != a["post_id"]:
                        raise SnapshotUnavailable("failure", "未取得与监控链接一致的作品，请核对来源")
                    work = snap.posts[0]
                collector = route["pinned"] if route and snap.channel == "login" else None
                status, detail, consumed, new_leads = await self.process(
                    a, rules, now, snap, collector=collector
                )
                if consumed:
                    checkpoint = {
                        **(next_state if snap.channel != "snapshot" else {}),
                        "windows": windows,
                        "mode": mode,
                        **({"collector": collector} if collector else {}),
                    }
            except SnapshotUnavailable as e:
                status, detail = e.status, str(e)
            with self.db() as db:
                if work:
                    db.execute(
                        "UPDATE work_targets SET title=COALESCE(?,title),author=COALESCE(?,author) WHERE owner=?",
                        (
                            None if work.title == "未提供标题" else work.title,
                            work.author,
                            account_id,
                        ),
                    )
                if checkpoint is not None:
                    db.execute(
                        "INSERT OR REPLACE INTO provider_state VALUES(?,?)",
                        (account_id, json.dumps(checkpoint, ensure_ascii=False)),
                    )
                db.execute(
                    "INSERT INTO account_display(owner,new_leads) VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET new_leads=excluded.new_leads",
                    (account_id, new_leads),
                )
                db.execute(
                    "UPDATE accounts SET status=?,detail=?,checked=?,success=CASE WHEN ?='ready' THEN ? ELSE success END WHERE id=?",
                    (
                        status,
                        detail,
                        now.timestamp(),
                        status,
                        now.timestamp(),
                        account_id,
                    ),
                )
            return {"status": status, "detail": detail}

    async def process(self, a, rules, now, snap, *, collector=None):
        channel = {
            "snapshot": "授权来源快照",
            "public": "免登网页",
            "login": "本机登录网页",
            "justoneapi": "JustOneAPI",
        }
        prefix = (
            ("合成演练" if snap.source == "synthetic" else channel[snap.channel])
            + " · "
            + snap.captured.isoformat()
            + " · "
        )
        if snap.discovery_status in ("blocked", "failure"):
            return snap.discovery_status, prefix + "来源未能发现账号作品", False, None
        if a["post_id"] and snap.posts[0].comments_status in ("blocked", "failure"):
            return (
                snap.posts[0].comments_status,
                prefix + "未读到此作品的公开评论",
                False,
                None,
            )
        self.cleanup(rules)
        flags = set()
        status = snap.discovery_status
        if status == "partial":
            flags.add("作品仅部分可见")
        if (now - snap.captured).total_seconds() > rules.interval * 60:
            flags.add("快照未在本检查周期更新")
        count = checked = posts = semantic_attempts = 0
        consumed = True
        model_failed = False
        verified = False
        with self.db() as db:
            seen = dict(
                db.execute(
                    "SELECT s.uid,s.rule FROM seen s JOIN accounts a ON a.id=s.owner WHERE a.platform=?",
                    (a["platform"],),
                )
            )
            keys = dict(
                db.execute(
                    """SELECT k.identity,k.uid FROM comment_keys k JOIN seen s ON s.uid=k.uid
                   JOIN accounts a ON a.id=s.owner WHERE a.platform=?""",
                    (a["platform"],),
                )
            )
            legacy_accounts = [
                r[0]
                for r in db.execute(
                    "SELECT account FROM accounts WHERE platform=? AND NOT account LIKE 'work:%'",
                    (a["platform"],),
                )
            ]
            linked = {
                r[0]
                for r in db.execute(
                    "SELECT uid FROM lead_targets WHERE owner=?", (a["id"],)
                )
            }

        rule_key = digest(
            rules.mode,
            rules.keywords,
            rules.exclusions,
            rules.goal,
            rules.model,
            rules.port,
        )

        async def local(text):
            nonlocal verified
            if not verified:
                await matching.check_model(rules)
                verified = True
            return await matching.infer(rules, text)

        def in_window(value, days):
            if value is None or value > snap.captured:
                flags.add("部分时间不确定")
                return False
            return (now - value).total_seconds() <= days * DAY

        for post in snap.posts:
            if not a["post_id"] and post.author_id and post.author_id != a["account"]:
                flags.add("部分作品作者与监控账号不符，已跳过")
                continue
            if not a["post_id"] and not in_window(post.published, rules.post_days):
                continue
            posts += 1
            if post.comments_status != "ready":
                flags.add(
                    {
                        "partial": "评论仅部分可见",
                        "blocked": "评论访问受限",
                        "failure": "评论读取失败",
                    }[post.comments_status]
                )
            if post.comments_status in ("blocked", "failure"):
                continue
            for c in post.comments:
                if not in_window(c.published, rules.comment_days):
                    continue
                identity = digest(snap.source, a["platform"], post.id, c.id)
                uid = keys.get(identity)
                if uid is None:
                    uid = next(
                        (
                            old
                            for account in legacy_accounts
                            if (
                                old := digest(
                                    snap.source, a["platform"], account, post.id, c.id
                                )
                            )
                            in seen
                        ),
                        identity,
                    )
                    keys[identity] = uid
                if seen.get(uid) in ("keep", rule_key):
                    if uid not in linked:
                        with self.db() as db:
                            self.link_comment(db, identity, uid, a["id"])
                            if post.author:
                                db.execute(
                                    """UPDATE leads SET payload=json_set(payload,'$.work_author',?)
                                       WHERE uid=? AND json_extract(payload,'$.work_author') IS NULL""",
                                    (PRIVATE_CONTACT.sub("[已隐去]", post.author), uid),
                                )
                        linked.add(uid)
                    continue
                if checked >= (200 if rules.mode in ("keyword", "either") else 12):
                    flags.add("单轮判断上限，剩余评论下轮继续")
                    consumed = False
                    continue
                text = PRIVATE_CONTACT.sub("[已隐去]", c.text)
                pending = rules.mode == "either" and (
                    model_failed or semantic_attempts >= 12
                )
                if not pending:
                    semantic_attempts += rules.mode == "either"
                    try:
                        reason = await asyncio.wait_for(
                            matching.classify(rules, text, local), timeout=25
                        )
                    except (matching.ModelUnavailable, asyncio.TimeoutError) as e:
                        if rules.mode != "either":
                            return (
                                "partial" if checked else "failure",
                                prefix
                                + f"本轮新增 {count} 条；"
                                + (str(e) or "本机判断超时；保留重试"),
                                False,
                                count,
                            )
                        model_failed = pending = True
                if pending:
                    consumed = False
                    flags.add("语义判断待补；关键词命中已照常入库")
                    reason = matching.keyword_reason(rules, text)
                    if not reason:
                        continue
                checked += 1
                profile = None
                if c.profile and snap.source != "synthetic":
                    try:
                        platform, ident = profile_identity(c.profile)
                        if platform == a["platform"]:
                            profile = profile_url(platform, ident)
                    except ValueError:
                        pass  # Unconfirmed profile links are not displayed.
                state = "pending" if pending else "keep" if reason else rule_key
                seen[uid] = state
                if collector and collector.get("accountId"):
                    self.scopes.binding(self, a["platform"], collector)
                with self.db() as db:
                    db.execute(
                        "INSERT INTO seen VALUES(?,?,?,?) ON CONFLICT(uid) DO UPDATE SET rule=excluded.rule",
                        (
                            uid,
                            a["id"],
                            c.published.timestamp() + rules.comment_days * DAY,
                            state,
                        ),
                    )
                    self.link_comment(db, identity, uid, a["id"])
                    linked.add(uid)
                    if reason:
                        url = post.url.split("?")[0] if post.url else None
                        allowed = {
                            post_url(a["platform"], post.id),
                            post_url(a["platform"], post.id, photo=True),
                        }
                        if snap.source == "synthetic" or url not in allowed:
                            url = None
                        elif a["platform"] == "xiaohongshu":
                            url = share_link(url, urlsplit(post.url).query)
                        payload = dict(
                            **({"collector": collector} if collector else {}),
                            source=snap.source,
                            channel=snap.channel,
                            platform=a["platform"],
                            title=post.title,
                            work_author=PRIVATE_CONTACT.sub("[已隐去]", post.author)
                            if post.author
                            else None,
                            url=url,
                            text=text,
                            published=c.published.timestamp(),
                            author=c.author,
                            author_id=c.author_id,
                            profile=profile,
                            reason=reason,
                        )
                        serialized = json.dumps(payload)
                        if db.execute(
                            "INSERT OR IGNORE INTO leads VALUES(?,?,?)",
                            (uid, now.timestamp(), serialized),
                        ).rowcount:
                            count += 1
                        elif not pending:
                            db.execute(
                                """UPDATE leads SET payload=json_set(?, '$.work_author',
                                    COALESCE(json_extract(?,'$.work_author'),json_extract(payload,'$.work_author')))
                                   WHERE uid=?""",
                                (serialized, serialized, uid),
                            )
        return (
            ("partial" if flags else "ready"),
            prefix
            + f"窗口内作品 {posts} 篇；新判断 {checked} 条；新增线索 {count} 条"
            + ("；" + snap.detail if snap.detail else "")
            + "".join("；" + f for f in sorted(flags)),
            consumed,
            count,
        )

    @staticmethod
    def link_comment(db, identity, uid, owner):
        db.execute("INSERT OR IGNORE INTO comment_keys VALUES(?,?)", (identity, uid))
        db.execute("INSERT OR IGNORE INTO lead_targets VALUES(?,?)", (uid, owner))

    async def tick(self):
        if not self.path.exists() or self.lock.locked():
            return
        rules = self.rules()
        self.cleanup(rules)
        if rules.automatic and rules.configured():
            with self.db() as db:
                ids = [
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM accounts WHERE enabled=1 ORDER BY checked,id"
                    )
                ]
            for account_id in ids:
                await self.scan(account_id, due=True)

    async def schedule(self):
        while True:
            try:
                for radar in self.scopes.scheduled() if self.scopes else [self]:
                    try:
                        await radar.tick()
                    except (HTTPException, sqlite3.Error, OSError, ValueError):
                        logging.getLogger(__name__).warning("雷达工作区检查未完成，已保留原记录")
            except (HTTPException, sqlite3.Error, OSError):
                logging.getLogger(__name__).exception("潜在客户雷达：定时检查未完成")
            await asyncio.sleep(30)
