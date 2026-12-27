"""Local operating-account directory. Platform logins are separate legacy identities."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from uuid import uuid4

from fastapi import HTTPException

from .harnesses.store import write_json
from .runtime_control import runtime_directory
from .file_lock import FileLock


AUTHENTICATION_ACTIONS = frozenset(("identity", "login", "credentials", "logout", "collect"))
TIMED_READ_ACTIONS = frozenset(("collect", "browser_draft_read"))
SIMULATION_ACTIONS = frozenset(("identity", "collect", "publish", "cancel"))
WECHAT_APP_ID = re.compile(r"wx[0-9a-f]{16}")
ZHIHU_ARTICLE_ID = re.compile(r"[0-9]{1,20}")
MAX_ZHIHU_COMMENT_ARTICLES = 100


_ADAPTERS = {"xiaohongshu": "xhs_publish.py"}
_SCRIPT_ROOT = Path(__file__).resolve().parents[1] / "skills/shared/scripts"


def adapter_missing(platform):
    # The bundled Douyin helper only prepares manual handoffs.
    if platform == "douyin":
        return True
    script = _ADAPTERS.get(platform)
    return bool(script and not (_SCRIPT_ROOT / script).is_file())


def available_actions(platform, mode, actions):
    if mode == "authentication" and adapter_missing(platform):
        return [action for action in actions if action == "collect"]
    return actions


# Match only self identifiers returned by a platform's authenticated endpoint.
# Opaque IDs remain case-sensitive. Grant strings are never rewritten in storage.
_SELF_IDS = {
    "twitter-x": r"@?[A-Za-z0-9_]{1,15}",
    "douyin": r"[1-9][0-9]{0,39}",
    "bilibili": r"[1-9][0-9]{0,39}",
    "juejin": r"[1-9][0-9]{0,39}",
    "zhihu": r"[A-Za-z0-9_-]{1,128}",
    "xiaohongshu": r"[A-Za-z0-9_-]{1,128}",
    "wechat-oa": r"gh_[0-9a-zA-Z_]{4,80}",
    "weixin-channels": r"[A-Za-z0-9._-]{1,192}(?:@finder)?",
    "kuaishou": r"[1-9][0-9]{0,39}",
}


def subject_key(platform, value):
    """Local ownership key, including legacy labels that cannot attest identity."""
    value = value.strip()
    if platform == "twitter-x" and value.isascii():
        return value.removeprefix("@").lower()
    if platform in {"douyin", "bilibili", "juejin", "kuaishou"} and re.fullmatch(r"[0-9]+", value):
        return value.lstrip("0") or "0"
    return value


def verified_subject(platform, value):
    pattern = _SELF_IDS.get(platform)
    if not pattern or not isinstance(value, str) or not re.fullmatch(pattern, value):
        return None
    return subject_key(platform, value)


def _valid_zhihu_article_id(article_id):
    return isinstance(article_id, str) and ZHIHU_ARTICLE_ID.fullmatch(article_id) is not None


@dataclass(frozen=True)
class BindingContext:
    account_id: str
    generation: int
    platform: str
    subject: str
    directory: Path
    mode: str

    @property
    def credential_reference(self):
        return self.directory / "authorization.json"

    @property
    def identity_hold(self):
        return self.directory / "identity-pending.json"

    def check_session(self, action):
        if (self.mode == "authentication" and action not in {"login", "logout", "identity"}
                and os.path.lexists(self.identity_hold)):
            raise HTTPException(409, "平台本人身份尚未核实，已暂停该账号操作。请在账号页重新校验或登录绑定的账号。")
        return self


class AccountDirectory:
    def __init__(self, app):
        override = os.environ.get("SUPERMARKETING_OPERATIONS_DIR")
        self.root = (
            Path(override) if override else runtime_directory(app) / "operations"
        )

    @contextmanager
    def db(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "accounts.sqlite3", timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS account (
                    id TEXT PRIMARY KEY, platform TEXT NOT NULL, name TEXT NOT NULL,
                    revision INTEGER NOT NULL, generation INTEGER NOT NULL, grant_id TEXT UNIQUE,
                    subject TEXT, note TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS command (
                    key TEXT PRIMARY KEY, digest TEXT NOT NULL, response TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS event (
                    seq INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES account(id),
                    action TEXT NOT NULL, revision INTEGER NOT NULL, generation INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identity_cache (
                    id TEXT NOT NULL, generation INTEGER NOT NULL, subject TEXT NOT NULL,
                    checked REAL NOT NULL, PRIMARY KEY(id, generation)
                );
            """
            )
            with db:
                yield db

    @staticmethod
    def _row(db, account_id):
        row = db.execute("SELECT * FROM account WHERE id=?", (account_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "经营账号不存在")
        return row

    @staticmethod
    def _view(row):
        return {
            "workspaceId": "local",
            "accountId": row["id"],
            "platform": row["platform"],
            "displayName": row["name"],
            "revision": row["revision"],
            "bindingGeneration": row["generation"],
            "subject": row["subject"],
            "bound": bool(row["grant_id"]),
        }

    def get(self, account_id):
        with self.db() as db:
            return self._view(self._row(db, account_id))

    def list_accounts(self, *, overview=False, viewer=None):
        with self.db() as db:
            from .account_package_profile import public_profile

            db.execute("BEGIN")
            accounts = [self._view(row) for row in db.execute("SELECT * FROM account ORDER BY rowid")]
            if overview and db.execute("SELECT 1 FROM sqlite_master WHERE name='package_head'").fetchone():
                rows = db.execute("""
                    SELECT h.account,h.active,v.body FROM package_head h
                    JOIN package_version v ON v.account=h.account AND v.version=h.active
                    WHERE h.active>0
                """)
                summaries = {row[0]: public_profile(json.loads(row[2]), row[1], row[0] == viewer) for row in rows}
                for account in accounts:
                    if account["accountId"] in summaries:
                        account["overview"] = summaries[account["accountId"]]
            return accounts

    def _grants(self):
        # Local provisioner owns the catalogue. Clients cannot supply paths or claims.
        path = self.root / "authorized-bindings.json"
        if not path.exists():
            return {}
        try:
            grants = json.loads(path.read_text())
            if not isinstance(grants, dict):
                raise ValueError
            return grants
        except (ValueError, OSError):
            raise HTTPException(503, "本机授权目录不可读取") from None

    def options(self, platform):
        with self.db() as db:
            occupied = self._occupied(db, {"platform": platform, "id": ""})
        now = time.time()
        return [
            {"id": key, "subject": grant["subject"], "mode": grant["mode"]}
            for key, grant in self._grants().items()
            if key.strip() and len(key) <= 180 and "identity" in self._grant_status(grant, platform, now)[1]
            and "preparedForAccount" not in grant
            and subject_key(platform, grant["subject"]) not in occupied
        ]

    @staticmethod
    def _grant_status(grant, platform, now):
        if not isinstance(grant, dict):
            return "unavailable", []
        mode = grant.get("mode")
        expires = grant.get("expires")
        subject = grant.get("subject")
        actions = grant.get("actions")
        if (grant.get("platform") != platform or mode not in ("simulation", "authentication")
                or type(expires) not in (int, float) or (isinstance(expires, float) and not isfinite(expires))
                or not isinstance(subject, str) or not subject.strip()
                or not isinstance(actions, list) or not all(isinstance(action, str) for action in actions)):
            return "unavailable", []
        if expires <= now:
            return "expired", []
        allowed = AUTHENTICATION_ACTIONS if mode == "authentication" else SIMULATION_ACTIONS
        if mode == "authentication" and adapter_missing(platform):
            allowed = {"collect", "identity"}
        if (mode == "authentication" and platform == "wechat-oa" and "identity" in actions
                and re.fullmatch(r"gh_[0-9a-zA-Z_]{4,80}", subject)):
            allowed = allowed | {"browser_draft", "browser_draft_read"}
        app_id = grant.get("draftReadAppId")
        if (mode == "authentication" and platform == "wechat-oa" and "identity" in actions
                and "draft_read" in actions and isinstance(app_id, str) and WECHAT_APP_ID.fullmatch(app_id)):
            allowed = allowed | {"draft_read", "draft_create"}
        article_ids = grant.get("commentReadArticleIds")
        if (mode == "authentication" and platform == "zhihu" and "identity" in actions
                and isinstance(article_ids, list) and 0 < len(article_ids) <= MAX_ZHIHU_COMMENT_ARTICLES
                and all(_valid_zhihu_article_id(article_id) for article_id in article_ids)):
            allowed = allowed | {"comment_read"}
        permitted = allowed.intersection(actions)
        # Malformed optional deadlines must never become unlimited reads.
        deadlines = grant.get("actionExpires", {})
        if not isinstance(deadlines, dict):
            permitted = permitted - TIMED_READ_ACTIONS
        else:
            permitted = permitted - {
                action for action in TIMED_READ_ACTIONS if action in deadlines
                and not AccountDirectory.valid_deadline(deadlines[action], expires, now)
            }
        return mode, sorted(permitted)

    @staticmethod
    def valid_deadline(value, expires, now):
        return type(value) in (int, float) and now < value <= expires

    @staticmethod
    def collection_only(db, account_id):
        """Keep an explicit collection-only restriction even across a rebind."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_choice'").fetchone():
            return False
        return db.execute(
            "SELECT 1 FROM source_choice WHERE account=? AND role='collect'", (str(account_id),)
        ).fetchone() is not None

    @classmethod
    def require_publish_allowed(cls, db, account_id):
        if cls.collection_only(db, account_id):
            raise HTTPException(403, "此经营账号仅用于采集，请切换发布账号。")

    def _binding_context(self, row, mode):
        account = row["id"]
        if not account or account in (".", "..") or Path(account).name != account:
            raise ValueError("invalid account directory")
        directory = self.root.resolve() / "bindings" / account / str(row["generation"])
        if directory.resolve() != directory:
            raise ValueError("redirected binding directory")
        return BindingContext(account, row["generation"], row["platform"], row["subject"], directory, mode)

    def _verified_binding(self, row, mode):
        """Read one local reference for status, direct actions and platform-specific scopes."""
        context = self._binding_context(row, mode)
        path = context.credential_reference
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("invalid binding reference")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), encoding="utf-8") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("binding reference changed")
            reference = json.load(stream)
        if (not isinstance(reference, dict) or reference.get("grantId") != row["grant_id"]
                or reference.get("mode") != mode):
            raise ValueError("binding reference mismatch")
        # Older per-generation references contained only the grant and mode.
        if "accountId" in reference or "generation" in reference:
            if (reference.get("accountId") != row["id"] or type(reference.get("generation")) is not int
                    or reference["generation"] != row["generation"]):
                raise ValueError("binding owner mismatch")
        return context

    @staticmethod
    def _occupied(db, row):
        return {subject_key(row["platform"], other["subject"]) for other in db.execute(
            "SELECT subject FROM account WHERE platform=? AND id<>? AND grant_id IS NOT NULL",
            (row["platform"], row["id"]),
        )}

    def _unique_owner(self, db, row):
        if row["grant_id"] and subject_key(row["platform"], row["subject"]) in self._occupied(db, row):
            raise HTTPException(409, "同一平台身份已绑定多个账号，请先解除重复绑定")

    def binding_status(self, account_id, generation, *, explain=False, external=False):
        """Expose the selected generation's usable authorization and safe binding choices."""
        with self.db() as db:
            row = self._row(db, account_id)
            if type(generation) is not int or row["generation"] != generation:
                raise HTTPException(409, "绑定代次已变更，请刷新经营账号")
            status = {
                "accountId": account_id, "bindingGeneration": generation,
                "state": "unbound" if not row["grant_id"] else "unavailable",
                "actions": [], "catalogueAvailable": True, "grants": [],
            }
            try:
                grants = self._grants()
            except HTTPException as exc:
                if exc.status_code != 503:
                    raise
                status["catalogueAvailable"] = False
                return status

            used_subjects = self._occupied(db, row)
            used_grants = {other[0] for other in db.execute(
                "SELECT grant_id FROM account WHERE id<>? AND grant_id IS NOT NULL", (account_id,)
            )}
            reasons = set()
            now = time.time()
            for key, grant in grants.items():
                if not isinstance(grant, dict) or grant.get("platform") != row["platform"]:
                    continue
                if grant.get("preparedForAccount", account_id) != account_id:
                    continue
                mode, actions = self._grant_status(grant, row["platform"], now)
                if mode == "expired":
                    reasons.add("授权已过期")
                elif not key.strip() or len(key) > 180 or "identity" not in actions:
                    reasons.add("授权不可用或缺少身份核验权限")
                elif key in used_grants or subject_key(row["platform"], grant["subject"]) in used_subjects:
                    reasons.add("该平台身份已归属其他经营账号")
                else:
                    status["grants"].append({
                        "id": key, "subject": grant["subject"], "mode": mode, "actions": actions,
                    })
            if explain:
                status["excludedReasons"] = sorted(reasons)

            key = row["grant_id"]
            if not key:
                return status
            if key not in grants:
                return {**status, "state": "missing"}
            grant = grants[key]
            state, actions = self._grant_status(grant, row["platform"], now)
            if state in ("unavailable", "expired"):
                return {**status, "state": state}
            if (grant.get("preparedForAccount", account_id) != account_id or grant["subject"] != row["subject"]
                    or subject_key(row["platform"], row["subject"]) in used_subjects):
                return {**status, "state": "changed"}
            try:
                context = self._verified_binding(row, state)
            except (OSError, RuntimeError, ValueError):
                return status
            if self.collection_only(db, account_id):
                actions = [action for action in actions if action not in {"publish", "draft_create", "browser_draft"}]
            if explain:
                status["expires"] = grant["expires"]
                if state == "authentication" and os.path.lexists(context.identity_hold):
                    status["identityPending"] = True
                deadlines = grant.get("actionExpires")
                if isinstance(deadlines, dict):
                    status["actionExpires"] = {
                        action: value for action, value in deadlines.items()
                        if action in TIMED_READ_ACTIONS and action in grant["actions"]
                        and self.valid_deadline(value, grant["expires"], 0)
                    }
            # A valid local grant still protects draft access and manual handoffs.
            # Only the external projection advertises executable platform operations.
            if external:
                actions = available_actions(row["platform"], state, actions)
            return {**status, "state": state, "actions": actions}

    def _grant(self, key, platform, action):
        if action == "comment_read":
            raise HTTPException(403, "读取知乎评论须指定已授权的文章")
        grant = self._grants().get(key)
        mode, actions = self._grant_status(grant, platform, time.time())
        if mode in {"unavailable", "expired"}:
            raise HTTPException(409, "绑定授权已过期或不可用，请重新绑定")
        # Existing browser-draft grants can inspect their own acknowledged drafts.
        # A dedicated reader has no corresponding right to create or publish.
        reads_own_draft = action == "browser_draft_read" and "browser_draft" in actions
        if action not in actions and not reads_own_draft:
            raise HTTPException(403, "当前授权未包含此动作")
        if mode == "authentication" and action in {"draft_create", "draft_read"}:
            raise HTTPException(403, "当前授权未包含此动作")
        return grant

    def _resolve(self, row, generation, action, *, history_only=False):
        if type(generation) is not int or row["generation"] != generation:
            raise HTTPException(409, "绑定代次已变更，原操作已拒绝")
        if not row["grant_id"]:
            raise HTTPException(409, "账号尚未绑定，可继续内部经营")
        grant = self._grant(row["grant_id"], row["platform"], action)
        if grant.get("preparedForAccount", row["id"]) != row["id"] or grant["subject"] != row["subject"]:
            raise HTTPException(409, "外部身份已变更，请重新绑定")
        try:
            context = self._verified_binding(row, grant["mode"])
            return context if history_only and action == "collect" else context.check_session(action)
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(409, "该代绑定的本机凭据引用不可用，请核对后重新绑定") from None

    def require_live_binding(self, platform, account_id, generation, action):
        if account_id is None and generation is None:
            return
        if not account_id or generation is None:
            raise HTTPException(422, "经营动作须指定账号与绑定代次")
        context = self.resolve(account_id, generation, action)
        if context.platform != platform:
            raise HTTPException(403, "绑定与目标平台不同")
        if context.mode == "simulation":
            raise HTTPException(403, "模拟绑定仅限本地演练，未调用平台")
        return context

    def resolve(self, account_id, generation, action):
        with self.db() as db:
            if action in ("publish", "draft_create", "browser_draft"):
                self.require_publish_allowed(db, account_id)
            row = self._row(db, account_id)
            self._unique_owner(db, row)
            context = self._resolve(row, generation, action)
            if not available_actions(row["platform"], context.mode, [action]):
                raise HTTPException(409, "未安装该平台登录与发布适配器，可继续使用人工交接")
            return context

    def zhihu_comment_scope(self, account_id, generation, article_id):
        """Require an active Zhihu binding explicitly authorized for this article."""
        refused = "当前知乎绑定缺少此文章的评论读取授权。"
        if not _valid_zhihu_article_id(article_id):
            raise HTTPException(403, refused)
        with self.db() as db:
            row = self._row(db, account_id)
            if (row["platform"] != "zhihu" or type(generation) is not int or row["generation"] != generation
                    or not row["grant_id"]):
                raise HTTPException(403, refused)
            grant = self._grants().get(row["grant_id"])
            mode, actions = self._grant_status(grant, "zhihu", time.time())
            if ("comment_read" not in actions or grant["subject"] != row["subject"]
                    or article_id not in grant["commentReadArticleIds"]):
                raise HTTPException(403, refused)
            try:
                self._unique_owner(db, row)
                return self._verified_binding(row, mode).check_session("comment_read")
            except (OSError, RuntimeError, ValueError):
                raise HTTPException(403, refused) from None

    def wechat_draft_read_scope(self, account_id, generation, subject, app_id):
        """Require a current local grant to read this original account's draft."""
        refused = "原公众号账号未获得本次草稿读取授权。"
        if not isinstance(app_id, str) or not WECHAT_APP_ID.fullmatch(app_id):
            raise HTTPException(403, refused)
        binding, granted_app_id = self.wechat_draft_preparation_scope(account_id, generation)
        if binding.subject != subject or granted_app_id != app_id:
            raise HTTPException(403, refused)
        return binding

    def wechat_draft_preparation_scope(self, account_id, generation, *, action="draft_read"):
        """Resolve the owner's pinned AppID without loading provider credentials."""
        refused = "当前公众号绑定缺少可核对的具名草稿授权。"
        if action not in ("draft_read", "draft_create"):
            raise ValueError("Unknown WeChat draft authorization")
        with self.db() as db:
            row = self._row(db, account_id)
            if action == "draft_create":
                self.require_publish_allowed(db, account_id)
            if (row["platform"] != "wechat-oa" or type(generation) is not int or row["generation"] != generation
                    or not row["grant_id"]):
                raise HTTPException(403, refused)
            grant = self._grants().get(row["grant_id"])
            mode, actions = self._grant_status(grant, "wechat-oa", time.time())
            if (mode != "authentication" or not {"draft_read", action}.issubset(actions)
                    or grant["subject"] != row["subject"]):
                raise HTTPException(403, refused)
            try:
                self._unique_owner(db, row)
                return self._verified_binding(row, mode).check_session(action), grant["draftReadAppId"]
            except (OSError, RuntimeError, ValueError):
                raise HTTPException(403, refused) from None

    def provision_wechat_binding(self, key, account_id, subject):
        """Bind a verified WeChat login to one operating account with draft-only access."""
        subject = verified_subject("wechat-oa", subject)
        if not subject:
            raise HTTPException(422, "公众号登录未返回有效的本人原始标识")
        account = self.get(account_id)
        if account["platform"] != "wechat-oa":
            raise HTTPException(422, "只有公众号经营账号可以使用扫码绑定")
        with self.db() as db:
            previous = db.execute("SELECT response FROM command WHERE key=?", (key,)).fetchone()
        if previous:
            response = json.loads(previous["response"])
            if response.get("accountId") == account_id and response.get("subject") == subject:
                return response
        grant_id = "wechat-" + hashlib.sha256(
            json.dumps([account_id, subject], separators=(",", ":")).encode()
        ).hexdigest()[:32]
        grant = {
            "platform": "wechat-oa",
            "subject": subject,
            "mode": "authentication",
            "expires": 32503680000,
            "actions": ["identity", "login", "browser_draft"],
        }
        with FileLock(self.root / "authorized-bindings.lock"):
            grants = self._grants()
            existing = grants.get(grant_id)
            if grant_id in grants:
                # Keep administrator-added read deadlines on a repeat scan.
                # Never recreate a removed write permission or reset the expiry.
                if self._grant_status(existing, "wechat-oa", time.time())[0] != "authentication" or (
                    {k: v for k, v in existing.items() if k not in ("actions", "actionExpires")}
                    != {k: v for k, v in grant.items() if k != "actions"}
                    or [a for a in existing["actions"] if a not in TIMED_READ_ACTIONS] != grant["actions"]
                ):
                    raise HTTPException(409, "扫码绑定记录与已有授权不一致，请核对本机授权目录")
            else:
                grants[grant_id] = grant
                write_json(self.root / "authorized-bindings.json", grants)
        return self.command(key, {
            "action": "bind",
            "accountId": account_id,
            "revision": account["revision"],
            "generation": account["bindingGeneration"],
            "grantId": grant_id,
        }, {"wechat-oa": {"name": "微信公众号"}})

    def command(self, key, payload, platforms):
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        action = payload["action"]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT * FROM command WHERE key=?", (key,)
            ).fetchone()
            if previous:
                if previous["digest"] != digest:
                    raise HTTPException(409, "同一命令标识已用于其他内容")
                return json.loads(previous["response"])
            account_id = payload.get("accountId")
            if action == "create":
                if (
                    payload["platform"] not in platforms
                    or not payload["displayName"].strip()
                ):
                    raise HTTPException(422, "请填写有效平台及显示名")
                account_id = str(uuid4())
                db.execute(
                    "INSERT INTO account(id,platform,name,revision,generation) VALUES(?,?,?,1,0)",
                    (account_id, payload["platform"], payload["displayName"].strip()),
                )
            else:
                row = self._row(db, account_id)
                if payload["generation"] != row["generation"]:
                    raise HTTPException(409, "绑定代次已变更，原操作已拒绝")
                if payload["revision"] != row["revision"]:
                    raise HTTPException(409, "账号版本已变更，请刷新后重试")
                if action == "edit":
                    if not payload["displayName"].strip():
                        raise HTTPException(422, "显示名不能为空")
                    db.execute(
                        "UPDATE account SET name=?,revision=revision+1 WHERE id=?",
                        (payload["displayName"].strip(), account_id),
                    )
                elif action == "save-note":
                    db.execute(
                        "UPDATE account SET note=?,revision=revision+1 WHERE id=?",
                        (payload["note"], account_id),
                    )
                elif action == "bind":
                    grant = self._grant(payload["grantId"], row["platform"], "identity")
                    if grant.get("preparedForAccount", account_id) != account_id:
                        raise HTTPException(409, "该身份仅可绑定到原指定经营账号")
                    taken = db.execute("SELECT 1 FROM account WHERE grant_id=? AND id<>?",
                                       (payload["grantId"], account_id)).fetchone()
                    if taken or subject_key(row["platform"], grant["subject"]) in self._occupied(db, row):
                        raise HTTPException(409, "此绑定身份已归属其他账号")
                    db.execute(
                        "UPDATE account SET generation=generation+1,revision=revision+1,grant_id=?,subject=? WHERE id=?",
                        (payload["grantId"], grant["subject"], account_id),
                    )
                    bound = self._row(db, account_id)
                    try:
                        context = self._binding_context(bound, grant["mode"])
                        context.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                        if context.credential_reference.is_symlink():
                            raise ValueError("redirected binding reference")
                        write_json(context.credential_reference, {
                            "grantId": bound["grant_id"], "mode": context.mode,
                            "accountId": account_id, "generation": bound["generation"],
                        })
                    except (OSError, RuntimeError, ValueError):
                        raise HTTPException(409, "无法保存本机凭据引用，请核对绑定目录") from None
                    self._resolve(bound, bound["generation"], "identity")
                elif action == "unbind":
                    db.execute(
                        "UPDATE account SET generation=generation+1,revision=revision+1,grant_id=NULL,subject=NULL WHERE id=?",
                        (account_id,),
                    )
                elif action == "identity":
                    self._unique_owner(db, row)
                    context = self._resolve(row, payload["generation"], "identity")
                    if not available_actions(row["platform"], context.mode, [action]):
                        raise HTTPException(409, "未安装该平台身份核验适配器")
                    if context.mode == "simulation" and os.getenv("SUPERMARKETING_RUN_FIXTURES") == "1":
                        from . import channel_rehearsal
                        if channel_rehearsal.enabled(self):
                            channel_rehearsal.check_identity(context)
                    # The binding-local database supplies an interprocess login lock.
                    with closing(
                        sqlite3.connect(context.directory / "login.sqlite3")
                    ) as login:
                        login.execute("BEGIN IMMEDIATE")
                        self._resolve(row, payload["generation"], "identity")
                        login.commit()
                    db.execute(
                        "INSERT OR REPLACE INTO identity_cache VALUES (?,?,?,?)",
                        (account_id, context.generation, context.subject, time.time()),
                    )
                else:
                    raise HTTPException(422, "未知账号命令")
            view = self._view(self._row(db, account_id))
            if action == "identity":
                view["verificationMode"] = context.mode
                view["verificationSource"] = "local-reference"
            db.execute(
                "INSERT INTO event(id,action,revision,generation) VALUES(?,?,?,?)",
                (account_id, action, view["revision"], view["bindingGeneration"]),
            )
            db.execute(
                "INSERT INTO command VALUES(?,?,?)", (key, digest, json.dumps(view))
            )
            return view

    def read_note(self, account_id, active_account):
        if active_account != account_id:
            raise HTTPException(403, "私有资料属于其他账号")
        with self.db() as db:
            return {"accountId": account_id, "note": self._row(db, account_id)["note"]}
