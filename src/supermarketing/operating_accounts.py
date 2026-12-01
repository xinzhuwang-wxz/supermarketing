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
import time
from uuid import uuid4

from fastapi import HTTPException


AUTHENTICATION_ACTIONS = frozenset(("identity", "login", "credentials", "logout", "collect"))
DOUYIN_PUBLISH_ACTIONS = AUTHENTICATION_ACTIONS | {"publish"}
SIMULATION_ACTIONS = frozenset(("identity", "collect", "publish", "cancel"))
WECHAT_APP_ID = re.compile(r"wx[0-9a-f]{16}")
ZHIHU_ARTICLE_ID = re.compile(r"[0-9]{1,20}")
MAX_ZHIHU_COMMENT_ARTICLES = 100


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


class AccountDirectory:
    def __init__(self, app):
        override = os.environ.get("SUPERMARKETING_OPERATIONS_DIR")
        runtime = os.environ.get("SUPERMARKETING_RUNTIME_DIR")
        runtime_path = Path(runtime).expanduser().resolve() if runtime else app.resolve() / ".supermarketing"
        self.root = Path(override).expanduser().resolve() if override else runtime_path / "operations"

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

    def list_accounts(self):
        with self.db() as db:
            return [
                self._view(row)
                for row in db.execute("SELECT * FROM account ORDER BY rowid")
            ]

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
        return [
            {"id": key, "subject": grant["subject"], "mode": grant["mode"]}
            for key, grant in self._grants().items()
            if grant["platform"] == platform
            and grant["expires"] > time.time()
            and grant["mode"] in {"simulation", "authentication"}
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
        if mode == "authentication" and platform == "douyin" and "identity" in actions:
            allowed = DOUYIN_PUBLISH_ACTIONS
        app_id = grant.get("draftReadAppId")
        if (mode == "authentication" and platform == "wechat-oa" and "identity" in actions
                and isinstance(app_id, str) and WECHAT_APP_ID.fullmatch(app_id)):
            allowed = allowed | {"draft_read", "draft_create"}
        article_ids = grant.get("commentReadArticleIds")
        if (mode == "authentication" and platform == "zhihu" and "identity" in actions
                and isinstance(article_ids, list) and 0 < len(article_ids) <= MAX_ZHIHU_COMMENT_ARTICLES
                and all(_valid_zhihu_article_id(article_id) for article_id in article_ids)):
            allowed = allowed | {"comment_read"}
        return mode, sorted(allowed.intersection(actions))

    def binding_status(self, account_id, generation):
        """Expose the selected generation's usable authorization and safe binding choices."""
        with self.db() as db:
            row = self._row(db, account_id)
            if row["generation"] != generation:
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

            occupied = list(db.execute(
                "SELECT grant_id,subject,platform FROM account WHERE id<>? AND grant_id IS NOT NULL",
                (account_id,),
            ))
            used_grants = {other["grant_id"] for other in occupied}
            used_subjects = {other["subject"] for other in occupied if other["platform"] == row["platform"]}
            now = time.time()
            for key, grant in grants.items():
                mode, actions = self._grant_status(grant, row["platform"], now)
                if (key.strip() and len(key) <= 180 and "identity" in actions
                        and key not in used_grants and grant["subject"] not in used_subjects):
                    status["grants"].append({
                        "id": key, "subject": grant["subject"], "mode": mode, "actions": actions,
                    })

            key = row["grant_id"]
            if not key:
                return status
            if key not in grants:
                return {**status, "state": "missing"}
            grant = grants[key]
            state, actions = self._grant_status(grant, row["platform"], now)
            if state in ("unavailable", "expired"):
                return {**status, "state": state}
            if grant["subject"] != row["subject"]:
                return {**status, "state": "changed"}
            context = BindingContext(account_id, generation, row["platform"], row["subject"],
                                     self.root / "bindings" / account_id / str(generation), state)
            try:
                reference = json.loads(context.credential_reference.read_text())
            except (OSError, ValueError):
                return status
            if (not isinstance(reference, dict) or reference.get("grantId") != key
                    or reference.get("mode") != state):
                return status
            return {**status, "state": state, "actions": actions}

    def _grant(self, key, platform, action):
        if action == "comment_read":
            raise HTTPException(403, "读取知乎评论须指定已授权的文章")
        grant = self._grants().get(key)
        if (
            not grant
            or grant["platform"] != platform
            or grant["expires"] <= time.time()
        ):
            raise HTTPException(409, "绑定授权已过期或不可用，请重新绑定")
        if grant["mode"] not in {"simulation", "authentication"} or action not in grant["actions"]:
            raise HTTPException(403, "当前授权未包含此动作")
        allowed = (DOUYIN_PUBLISH_ACTIONS
                   if platform == "douyin" and "identity" in grant["actions"] else AUTHENTICATION_ACTIONS)
        if grant["mode"] == "authentication" and action not in allowed:
            raise HTTPException(403, "当前授权未包含此动作")
        return grant

    def _resolve(self, row, generation, action):
        if row["generation"] != generation:
            raise HTTPException(409, "绑定代次已变更，原操作已拒绝")
        if not row["grant_id"]:
            raise HTTPException(409, "账号尚未绑定，可继续内部经营")
        grant = self._grant(row["grant_id"], row["platform"], action)
        if grant["subject"] != row["subject"]:
            raise HTTPException(409, "外部身份已变更，请重新绑定")
        try:
            directory = self.root.resolve() / "bindings" / row["id"] / str(generation)
            if directory.resolve() != directory:
                raise ValueError("authentication directory redirects outside the selected binding")
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(409, "认证目录与当前绑定不一致，请联系管理员核对") from None
        return BindingContext(
            row["id"],
            generation,
            row["platform"],
            row["subject"],
            directory,
            grant["mode"],
        )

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
            return self._resolve(self._row(db, account_id), generation, action)

    def zhihu_comment_scope(self, account_id, generation, article_id):
        """Require an active Zhihu binding explicitly authorized for this article."""
        refused = "当前知乎绑定缺少此文章的评论读取授权。"
        if not _valid_zhihu_article_id(article_id):
            raise HTTPException(403, refused)
        with self.db() as db:
            row = self._row(db, account_id)
            if (row["platform"] != "zhihu" or row["generation"] != generation
                    or not row["grant_id"]):
                raise HTTPException(403, refused)
            grant = self._grants().get(row["grant_id"])
            mode, actions = self._grant_status(grant, "zhihu", time.time())
            if ("comment_read" not in actions or grant["subject"] != row["subject"]
                    or article_id not in grant["commentReadArticleIds"]):
                raise HTTPException(403, refused)
            try:
                binding = self.root.resolve() / "bindings" / account_id / str(generation)
                context = BindingContext(account_id, generation, "zhihu", row["subject"], binding, mode)
                path = context.credential_reference
                if binding.resolve() != binding or path.is_symlink() or not path.is_file():
                    raise ValueError
                reference = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, RuntimeError, ValueError):
                raise HTTPException(403, refused) from None
            if (not isinstance(reference, dict) or reference.get("grantId") != row["grant_id"]
                    or reference.get("mode") != mode):
                raise HTTPException(403, refused)
            return context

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
            if (row["platform"] != "wechat-oa" or row["generation"] != generation
                    or not row["grant_id"]):
                raise HTTPException(403, refused)
            grant = self._grants().get(row["grant_id"])
            mode, actions = self._grant_status(grant, "wechat-oa", time.time())
            if (mode != "authentication" or not {"draft_read", action}.issubset(actions)
                    or grant["subject"] != row["subject"]):
                raise HTTPException(403, refused)
            binding = self.root.resolve() / "bindings" / account_id / str(generation)
            context = BindingContext(account_id, generation, "wechat-oa", row["subject"], binding, mode)
            try:
                if binding.resolve() != binding or context.credential_reference.is_symlink():
                    raise ValueError
                reference = json.loads(context.credential_reference.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise HTTPException(403, refused) from None
            if (not isinstance(reference, dict) or reference.get("grantId") != row["grant_id"]
                    or reference.get("mode") != mode):
                raise HTTPException(403, refused)
            return context, grant["draftReadAppId"]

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
                    taken = db.execute(
                        "SELECT id FROM account WHERE (grant_id=? OR (platform=? AND subject=?)) AND id<>?",
                        (
                            payload["grantId"],
                            row["platform"],
                            grant["subject"],
                            account_id,
                        ),
                    ).fetchone()
                    if taken:
                        raise HTTPException(409, "此绑定身份已归属其他账号")
                    db.execute(
                        "UPDATE account SET generation=generation+1,revision=revision+1,grant_id=?,subject=? WHERE id=?",
                        (payload["grantId"], grant["subject"], account_id),
                    )
                    context = self._resolve(
                        self._row(db, account_id), row["generation"] + 1, "identity"
                    )
                    context.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                    context.credential_reference.write_text(
                        json.dumps(
                            {"grantId": payload["grantId"], "mode": context.mode}
                        )
                    )
                    context.credential_reference.chmod(0o600)
                elif action == "unbind":
                    db.execute(
                        "UPDATE account SET generation=generation+1,revision=revision+1,grant_id=NULL,subject=NULL WHERE id=?",
                        (account_id,),
                    )
                elif action == "identity":
                    context = self._resolve(row, payload["generation"], "identity")
                    # The binding-local database supplies an interprocess login lock.
                    with closing(
                        sqlite3.connect(context.directory / "login.sqlite3")
                    ) as login:
                        login.execute("BEGIN IMMEDIATE")
                        try:
                            ref = json.loads(context.credential_reference.read_text())
                        except (OSError, ValueError):
                            raise HTTPException(
                                409, "该代绑定缺少本机凭据引用"
                            ) from None
                        if (
                            ref.get("grantId") != row["grant_id"]
                            or ref.get("mode") != context.mode
                        ):
                            raise HTTPException(409, "该代绑定的凭据引用不匹配")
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
