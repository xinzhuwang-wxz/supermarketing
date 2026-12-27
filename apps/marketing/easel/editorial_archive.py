"""Scoped, immutable editorial snapshots and an append-only local editor decision log."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import os
import sqlite3
from typing import Callable

from . import editorial_archive_rules as rules


Scope = tuple[str, str]


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(data):
    return sha256(data).hexdigest()


def _read(db, digest):
    row = db.execute("SELECT data FROM objects WHERE digest=?", (digest,)).fetchone()
    if not row or _digest(row[0]) != digest:
        raise ValueError("归档字节缺失或已改变，请恢复原始快照")
    return row[0]


def _put(db, data):
    digest = _digest(data)
    db.execute("INSERT OR IGNORE INTO objects VALUES(?,?)", (digest, data))
    if _read(db, digest) != data:
        raise ValueError("归档内容冲突")
    return digest


def _manifest(db, snapshot=None):
    if snapshot is None:
        row = db.execute("SELECT digest FROM snapshots ORDER BY rowid DESC LIMIT 1").fetchone()
        if not row:
            raise LookupError("请先导入采编归档")
        snapshot = row[0]
    elif not db.execute("SELECT 1 FROM snapshots WHERE digest=?", (snapshot,)).fetchone():
        raise LookupError("未找到指定历史快照")
    return snapshot, json.loads(_read(db, snapshot))


def _summary(snapshot, manifest):
    return dict(snapshot=snapshot, bytes=manifest["bytes"], **manifest["index"]["counts"])


class EditorialArchive:
    """Use a trusted live grant resolver, separate from the requested workflow and account.

    Import belongs to the local operator. Expose only query methods to workflows.
    Explicit editor actions additionally require a trusted current editor identity.
    """

    def __init__(
        self,
        archive_root: Path,
        requested_scope: Scope,
        authorized_scope: Callable[[], Scope | None],
        *,
        editor: Callable[[], str | None] | None = None,
    ):
        if (
            not isinstance(requested_scope, tuple)
            or len(requested_scope) != 2
            or any(not isinstance(k, str) or not k.strip() for k in requested_scope)
        ):
            raise ValueError("请同时指定工作流和账号")
        self._scope = requested_scope
        self._grant = authorized_scope
        self._editor = editor
        self._root = Path(archive_root).absolute()
        self._database = self._root / (_digest(_encode(requested_scope).encode()) + ".sqlite3")

    def _authorize(self):
        if self._grant() != self._scope:
            raise PermissionError("当前工作流或账号无归档权限")

    @contextmanager
    def _open(self, *, write=False, create=False):
        self._authorize()
        if self._root.is_symlink() or self._database.is_symlink():
            raise PermissionError("归档目录与数据库不能为链接")
        if create:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self._root.is_dir() or not self._database.is_file() and not create:
            raise LookupError("该工作流和账号没有归档")
        if (
            self._root.stat().st_mode & 0o077
            or hasattr(os, "getuid")
            and self._root.stat().st_uid != os.getuid()
        ):
            raise PermissionError("请使用仅本机当前用户可读写的私有目录")
        if create and not self._database.exists():
            self._database.touch(mode=0o600)
        info = self._database.stat()
        if info.st_mode & 0o077 or info.st_nlink != 1 or hasattr(os, "getuid") and info.st_uid != os.getuid():
            raise PermissionError("请核对归档文件的权限与归属")
        mode = "rw" if write else "ro"
        uri = self._database.as_uri() + "?mode=" + mode
        with closing(sqlite3.connect(uri, uri=True, timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if create:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT)"
                )
                db.execute("INSERT OR IGNORE INTO owner VALUES(1, ?)", (_encode(self._scope),))
                db.execute("CREATE TABLE IF NOT EXISTS objects (digest TEXT PRIMARY KEY, data BLOB NOT NULL)")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS snapshots (digest TEXT UNIQUE REFERENCES objects(digest), at TEXT)"
                )
                db.execute("""CREATE TABLE IF NOT EXISTS decisions (
                    request TEXT UNIQUE, payload TEXT NOT NULL, actor TEXT NOT NULL,
                    snapshot TEXT REFERENCES snapshots(digest), result TEXT NOT NULL)""")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner'").fetchone():
                raise LookupError("归档未完成，请用原参数重新导入")
            if db.execute("SELECT scope FROM owner WHERE id=1").fetchone() != (_encode(self._scope),):
                raise PermissionError("归档归属与当前账号或流程不符")
            yield db
            self._authorize()

    def import_profile(self, profile_id, *, expected_snapshot=None):
        """Freeze only the installed plugin declaration and its named skill files."""
        from .editorial_flow_requirements import pin
        from .editorial_profiles import profile

        self._authorize()
        selected = profile(profile_id)
        config = dict(profileId=profile_id, method="article")
        skills = pin(config)
        with self._open(write=True, create=True) as db:
            files, methods = {}, {}
            total = 0
            for skill in skills:
                name = skill["name"]
                methods[name] = {}
                for key, text in skill["files"].items():
                    data = text.encode("utf-8")
                    total += len(data)
                    files[f"skills/{name}/{key}"] = methods[name][key] = _put(db, data)
            latest = db.execute("SELECT digest FROM snapshots ORDER BY rowid DESC LIMIT 1").fetchone()
            previous = latest[0] if latest else None
            index = dict(
                profile=selected,
                release=config["generationProfile"],
                methods=methods,
                counts=dict(skills=len(skills), profileId=profile_id),
            )
            if previous:
                _, prior = _manifest(db, previous)
                if prior["index"] == index:
                    return dict(_summary(previous, prior), reused=True, current=True)
            if previous != expected_snapshot:
                raise ValueError("归档已变化，请核对当前版本后重试")
            if selected != profile(profile_id):
                raise ValueError("采编插件已变化，请刷新后重试")
            manifest = dict(
                schema=1, scope=self._scope, previous=previous, files=files, bytes=total, index=index
            )
            snapshot = _put(db, _encode(manifest).encode())
            db.execute(
                "INSERT INTO snapshots VALUES(?,?)", (snapshot, datetime.now(timezone.utc).isoformat())
            )
            return dict(_summary(snapshot, manifest), reused=False, current=True)

    def summary(self, snapshot=None):
        with self._open() as db:
            return _summary(*_manifest(db, snapshot))

    def verify(self, snapshot=None):
        """Check all referenced bytes and the archive database independently of the source."""
        with self._open() as db:
            key, manifest = _manifest(db, snapshot)
            if (
                db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA foreign_key_check").fetchall()
            ):
                raise ValueError("归档数据库校验失败")
            if sum(len(_read(db, d)) for d in manifest["files"].values()) != manifest["bytes"]:
                raise ValueError("归档长度不一致")
            return _summary(key, manifest)

    def mappings(self, snapshot=None):
        with self._open() as db:
            return _manifest(db, snapshot)[1]["index"]

    def columns(self, snapshot):
        """Project only the pinned declarations, without reopening the source settings."""
        if not snapshot:
            raise ValueError("请指定已授权的栏目快照")
        with self._open() as db:
            key, manifest = _manifest(db, snapshot)
            row = manifest["index"]["profile"]
            plugin = dict(id=row["id"], title=row["name"], enabled=True)
            return dict(snapshot=key, base=[], plugins=[plugin], enabled=[row["id"]])

    def files(self, snapshot=None):
        with self._open() as db:
            return _manifest(db, snapshot)[1]["files"]

    def evidence(self, name, snapshot=None) -> bytes:
        """Return inert bytes by exact logical name. Never serve them as executable HTML."""
        with self._open() as db:
            return _read(db, _manifest(db, snapshot)[1]["files"][name])

    def skill(self, name, snapshot=None):
        with self._open() as db:
            method = _manifest(db, snapshot)[1]["index"]["methods"][name]
            return {k: _read(db, d) for k, d in method.items()}

    def preferences(
        self, genre, article_id=None, *, snapshot=None, revision=None, generation=None, version=None
    ):
        with self._open() as db:
            decisions = [
                json.loads(row[0]) for row in db.execute("SELECT result FROM decisions ORDER BY rowid")
            ]
            if revision is not None and (type(revision) is not int or not 0 <= revision <= len(decisions)):
                raise ValueError("偏好版本不存在")
            _manifest(db, snapshot)
            visible = [
                d for d in decisions[:revision] if d.get("bindingGeneration", generation) == generation
            ]
            return rules.preferences(genre, visible, article_id, version=version)

    def query(self, action, **arguments):
        """Workflow allowlist. The host supplies the account grant and pins the snapshot."""
        operations = {
            "summary": self.summary,
            "columns": self.columns,
            "preferences": self.preferences,
            "skill": self.skill,
        }
        if action not in operations:
            raise PermissionError("工作流只能查询已授权的采编资料")
        return operations[action](**arguments)

    def history(self):
        with self._open() as db:
            return [
                dict(snapshot=s, actor=a, decision=json.loads(r))
                for s, a, r in db.execute("SELECT snapshot,actor,result FROM decisions ORDER BY rowid")
            ]

    def decide(self, request, *, target=None):
        """Append a confirmed edit or workflow decision."""
        self._authorize()
        actor = self._editor() if self._editor else None
        if not actor or request.get("confirmed") is not True:
            raise PermissionError("需要当前主编明确确认")
        rid, op = request.get("request_id"), request.get("op")
        choices = {"directive"}
        if target is not None:
            choices.update({"article", "shelve", "reopen", "finalize"})
        if not isinstance(rid, str) or not rid.strip() or op not in choices:
            raise ValueError("需要操作标识与有效的主编操作")
        allowed = {"request_id", "op", "confirmed", "field", "reason", "snapshot", "revision"}
        if op in {"article", "directive"}:
            allowed.update({"value", "genre"})
        if op != "directive":
            allowed.add("id")
        if set(request) - allowed:
            raise ValueError("主编操作包含未知字段")
        payload = _encode(request if target is None else dict(request, target=target))
        with self._open(write=True) as db:
            old = db.execute("SELECT payload,actor,result FROM decisions WHERE request=?", (rid,)).fetchone()
            if old:
                if old[:2] != (payload, actor):
                    raise ValueError("同一操作编号的内容或主编不同")
                return json.loads(old[2])
            snapshot, manifest = _manifest(db)
            revision = db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
            if request.get("snapshot") != snapshot or request.get("revision") != revision:
                raise ValueError("归档或偏好版本已变更，请重新核对")
            result = dict(request, at=datetime.now(timezone.utc).isoformat(), revision=revision + 1)
            if target is not None:
                result.update(target)
            field = request.get("field")
            if op in {"article", "directive"} and field not in rules.FIELDS:
                raise ValueError("请指定有效反馈字段")
            if op != "directive" and (
                not target or request.get("id") != target["id"] or target["origin"] != "flow"
            ):
                raise ValueError("未找到该稿件")
            if op in {"article", "directive"}:
                value, genre = request.get("value"), request.get("genre")
                if (
                    "value" not in request
                    or (value is not None and (not isinstance(value, str) or not value.strip()))
                    or not isinstance(genre, str)
                    or not genre.strip()
                    or (op == "article" and target["genre"] != genre)
                ):
                    raise ValueError("请核对偏好题材与方向，撤销时明确传入 null")
            db.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?)", (rid, payload, actor, snapshot, _encode(result))
            )
            if self._editor() != actor:
                raise PermissionError("主编授权已变更")
            return result
