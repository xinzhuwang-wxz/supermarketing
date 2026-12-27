"""Selection of topics and receipts shared by the desk, discussions and scheduling.

A successful create/edit and its receipt live in the same JSON replacement. Retirement
only stores identity, command keys, ownership and revisions. A crash between reserving those keys
and replacing the file does not turn the still-present topic into a successful deletion.
"""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import stat
import time
from uuid import uuid4

from .marketing_signals import preserve_campaign_owner, signal_database
from .recovery_fence import CONTROL, journal_control_present


class IdeaError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def fingerprint(content):
    return sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def public_fields(row):
    return {"revision": 1, **{k: v for k, v in row.items() if k not in {"_creation", "_edits"}}}


def receipts(row):
    if "_creation" in row:
        yield "create", row["_creation"]
    for change in row.get("_edits", ()):
        yield "update", change


def command_entries(row):
    account = row.get("accountId", "")
    for operation, marker in receipts(row):
        yield (fingerprint(marker["requestId"]), row["id"], operation, marker.get("account", account),
               marker.get("generation", 0 if account else None), marker.get("revision", 1))


def reserve_commands(db, entries, *, outside_cut=False):
    table = "recovery_idea_command" if outside_cut else "retired_idea_command"
    db.execute(f"""CREATE TABLE IF NOT EXISTS {table}(
        token TEXT PRIMARY KEY,idea TEXT NOT NULL,action TEXT NOT NULL,account TEXT NOT NULL,
        generation INTEGER,revision INTEGER NOT NULL)""")
    for entry in entries:
        db.execute(f"INSERT OR IGNORE INTO {table} VALUES(?,?,?,?,?,?)", entry)
        if tuple(db.execute(f"SELECT * FROM {table} WHERE token=?", entry[:1]).fetchone()) != entry:
            raise IdeaError(409, "该请求已关联其他操作，请核对选题库")


def retirement(row):
    # Even a pre-receipt topic can be matched by stable ID and original creation stamp.
    return row["id"], fingerprint(row.get("created")), row.get("accountId", ""), row.get("revision", 1)


def reserve_retirement(db, entry):
    db.execute("""CREATE TABLE IF NOT EXISTS retired_idea_record(
        idea TEXT PRIMARY KEY,created TEXT NOT NULL,account TEXT NOT NULL,revision INTEGER NOT NULL)""")
    db.execute("""INSERT INTO retired_idea_record VALUES(?,?,?,?) ON CONFLICT(idea)
                  DO UPDATE SET account=excluded.account,revision=excluded.revision
                  WHERE created=excluded.created AND revision<=excluded.revision""", entry)
    if tuple(db.execute("SELECT * FROM retired_idea_record WHERE idea=?", entry[:1]).fetchone()) != entry:
        raise IdeaError(409, "退役记录与选题身份或版本冲突，请核对原记录")


def _marker(request_id, content, account, generation, revision):
    return {"requestId": request_id, "sha256": fingerprint(content), "revision": revision,
            "account": account, "generation": (generation or 0) if account else None}


def _find(items, request_id):
    if not request_id:
        return None
    found = [(row, action, marker) for row in items for action, marker in receipts(row)
             if marker.get("requestId") == request_id]
    if len(found) > 1:
        raise IdeaError(409, "原请求指向多条记录，请回到选题库核对")
    return found[0] if found else None


def _one(items, identity):
    matches = [row for row in items if row.get("id") == identity]
    if len(matches) != 1:
        if matches:
            raise IdeaError(409, "选题编号重复，请核对原记录")
        raise IdeaError(404, "选题不存在")
    return matches[0]


@dataclass(frozen=True)
class IdeaRecords:
    path: Path
    operations: Path
    storage: object

    def read(self):
        try:
            try:
                mode = self.path.lstat().st_mode
            except FileNotFoundError:
                return []
            if not stat.S_ISREG(mode):
                raise ValueError("invalid idea store")
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                raise ValueError("invalid idea data")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("_edits", []), list):
                    raise ValueError("invalid idea row")
                if any(not isinstance(marker, dict) or not isinstance(marker.get("requestId"), str)
                       for _, marker in receipts(row)):
                    raise ValueError("invalid idea receipt")
            return rows
        except (OSError, ValueError):
            raise IdeaError(500, "选题数据无法读取或已损坏，原文件已保留，请先修复后再修改") from None

    def _retired(self, request_id):
        path = self.operations / "signals.sqlite3"
        if not request_id or not path.is_file():
            return None
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            for table in ("retired_idea_command", "recovery_idea_command"):
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    entry = db.execute(f"SELECT *,? AS outside_cut FROM {table} WHERE token=?",
                                       (table == "recovery_idea_command", fingerprint(request_id))).fetchone()
                    if entry:
                        return entry
        return None

    def lookup(self, request_id, account, generation):
        """Read one receipt, including the revision originally applied, without creating a database."""
        rows = self.read()
        match = _find(rows, request_id)
        if match:
            row, action, marker = match
            if (row.get("accountId", "") != account or marker.get("account", account) != account
                    or marker.get("generation", 0 if account else None) != generation):
                raise IdeaError(409, "选题归属或绑定已变化，请回到原账号查回")
            return {"state": "applied", "action": action, "id": row["id"],
                    "appliedRevision": marker.get("revision", 1), "idea": public_fields(row)}
        retired = self._retired(request_id)
        if not retired:
            return {"state": "missing"}
        if (retired["account"], retired["generation"]) != (account, generation):
            raise IdeaError(409, "选题归属或绑定已变化，请回到原账号查回")
        if retired["outside_cut"]:
            return {"state": "incomplete", "outsideCut": True,
                    "action": retired["action"], "id": retired["idea"]}
        if any(row.get("id") == retired["idea"] for row in rows):
            # A failed file replacement is recoverable with the original command.
            return {"state": "incomplete", "action": retired["action"], "id": retired["idea"]}
        return {"state": "deleted", "action": retired["action"], "id": retired["idea"],
                "appliedRevision": retired["revision"]}

    def _replay(self, rows, action, marker, identity=None):
        request_id = marker["requestId"]
        match = _find(rows, request_id)
        if match:
            current, applied, old = match
            if (action != applied or (identity and current["id"] != identity)
                    or current.get("accountId", "") != marker["account"]
                    or old.get("sha256") != marker["sha256"]):
                raise IdeaError(409, "本次内容或归属与原请求不同，请核对选题库")
            return current
        retired = self._retired(request_id)
        if retired and retired["outside_cut"]:
            raise IdeaError(409, "该请求在恢复水位之后已使用，请核对后续备份中的选题记录")
        if retired:
            raise IdeaError(409, "原选题已删除或正在删除，请核对选题库")
        return None

    def create(self, content, request_id, generation, validate):
        with self.storage.calendar_lock(self.path):
            rows = self.read()
            normalized = {**content, **{k: content.get(k, "") for k in ("accountId", "campaignId", "workId")}}
            if generation:
                normalized["bindingGeneration"] = generation
            account = normalized["accountId"]
            row = {"id": uuid4().hex[:12], "created": int(time.time()), "revision": 1, **content}
            if request_id:
                marker = _marker(request_id, normalized, account, generation, 1)
                existing = self._replay(rows, "create", marker)
                if existing:
                    validate(existing, False)
                    return existing
                if content.get("chatSource"):
                    for other in rows:
                        if other.get("chatSource") == content["chatSource"]:
                            if other.get("_creation", {}).get("sha256") != marker["sha256"]:
                                raise IdeaError(409, "本轮讨论已有选题，请查回原选题后编辑")
                            validate(other, False)
                            return other
                row["_creation"] = marker
            validate(row, True)
            self.storage.atomic_write(self.path, [row, *rows])
            return row

    def edit(self, identity, values, expected, generation, request_id, validate, *, require_revision=True):
        with self.storage.calendar_lock(self.path):
            rows = self.read()
            row = _one(rows, identity)
            account = values.get("accountId", row.get("accountId", ""))
            validate(row, account)
            revision = row.get("revision", 1)
            if request_id:
                marker = _marker(request_id, [identity, expected, generation, values], account, generation, revision + 1)
                previous = self._replay(rows, "update", marker, identity)
                if previous:
                    return previous
            if (require_revision or expected is not None) and revision != expected:
                raise IdeaError(409, "选题已变更，请刷新后核对再提交")
            if row.get("chatSource") and account != row.get("accountId", ""):
                raise IdeaError(409, "选题保留原讨论及其经营账号")
            if row.get("feedbackSource") and account != row.get("accountId", ""):
                raise IdeaError(409, "选题保留来源报告的经营账号")
            row.update(values)
            row["revision"] = revision + 1
            if request_id:
                row.setdefault("_edits", []).append(marker)
            self.storage.atomic_write(self.path, rows)
            return row

    def attach_report(self, identity, account, source, validate):
        with self.storage.calendar_lock(self.path):
            rows = self.read()
            row = _one(rows, identity)
            if row.get("accountId") != account or not validate():
                raise IdeaError(404, "当前账号没有此选题")
            if row.get("feedbackSource") == source:
                return row
            if row.get("feedbackSource"):
                raise IdeaError(409, "已保存的选题报告来源不能更换")
            row.update(feedbackSource=source, revision=row.get("revision", 1) + 1)
            self.storage.atomic_write(self.path, rows)
            return row

    def delete(self, identity, expected, generation, request_id, validate, *, require_revision=True):
        with self.storage.calendar_lock(self.path):
            rows = self.read()
            row = _one(rows, identity)
            account = row.get("accountId", "")
            validate(row)
            revision = row.get("revision", 1)
            if (require_revision or expected is not None) and revision != expected:
                raise IdeaError(409, "选题已变更，请刷新后核对再删除")
            if request_id and _find(rows, request_id):
                raise IdeaError(409, "该请求已关联其他操作，请核对选题库")
            retired = list(command_entries(row))
            if request_id:
                retired.append((fingerprint(request_id), identity, "delete", account,
                                (generation or 0) if account else None, revision))
            if request_id and (previous := self._retired(request_id)) and previous["outside_cut"]:
                raise IdeaError(409, "该请求在恢复水位之后已使用，请核对原选题")
            # A later common cut must also show an intact list without this ID.
            if (retired or journal_control_present(self.operations / CONTROL)
                    or account and (self.operations / "signals.sqlite3").is_file()):
                with signal_database(self.operations) as db:
                    preserve_campaign_owner(db, row)
                    reserve_retirement(db, retirement(row))
                    if retired:
                        reserve_commands(db, retired)
            self.storage.atomic_write(self.path, [item for item in rows if item is not row])
            return {"ok": True, "deleted": identity}
