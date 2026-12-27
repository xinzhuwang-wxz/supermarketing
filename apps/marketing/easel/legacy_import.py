"""Read-only import of an explicitly selected legacy snapshot into a private archive."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile

from fastapi import HTTPException


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reference_kind(path):
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/") or ".." in parts or "\\" in path:
        raise HTTPException(422, "旧来源包含不安全路径")
    if (
        len(parts) == 3
        and parts[0] == "profiles"
        and parts[-1]
        in {
            "identity.md",
            "style.md",
            "audience.md",
            "platforms.md",
            "preferences.md",
            "memory.md",
        }
    ):
        return "画像"
    if parts[:1] != ("outputs",) or len(parts) < 2:
        raise HTTPException(422, "旧来源不属于声明的业务数据")
    if path == "outputs/_schedule.json":
        return "排期"
    if path == "outputs/_ideas.json":
        return "选题"
    if parts[1] == "_sessions" and path.endswith(".json"):
        return "会话"
    if parts[1] == "_analytics" and path.endswith(".json"):
        return "统计"
    if (
        len(parts) == 5
        and parts[1:3] == ("_publish", "operations")
        and re.fullmatch("[0-9a-f]{32}", parts[3])
    ):
        if parts[-1] == "operation.json":
            return "平台操作"
        if parts[-1] == "receipt.json":
            return "平台收据"
    if (
        parts[1] == "_publish"
        and len(parts) == 4
        and parts[2] == "manual"
        and path.endswith(".zip")
    ):
        return "人工稿包"
    if (
        len(parts) == 3
        and not parts[1].startswith((".", "_"))
        and parts[2] == ".easel.json"
    ):
        return "项目清单"
    if not any(p.startswith((".", "_")) for p in parts[1:]):
        return "项目文件"
    raise HTTPException(422, "来源包含凭据、运行状态或未声明的内部文件")


def parse_rows(kind, path, data):
    if kind in ("画像", "项目文件", "项目清单", "人工稿包"):
        return [(path, "", "原文件", "", "")]
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError):
        return [(path, "", "解析冲突", "", "旧 JSON 无法解析")]
    if kind in ("选题", "排期"):
        if not isinstance(obj, list):
            return [(path, "", "解析冲突", "", "旧集合类型不符")]
        result = []
        for row in obj:
            if not isinstance(row, dict):
                result.append(("", "", "解析冲突", "", "记录类型不符"))
                continue
            source = row.get("source", "")
            url = row.get("url", "")
            phase = "人工声明" if source == "manual" and url else "旧" + kind + "状态"
            result.append((row.get("id", ""), url, phase, row.get("status", ""), ""))
        return result
    if not isinstance(obj, dict):
        return [(path, "", "解析冲突", "", "旧记录类型不符")]
    if kind == "会话":
        identity = (
            obj.get("native_id")
            or obj.get("session_id")
            or obj.get("id")
            or PurePosixPath(path).stem
        )
        return [(identity, "", "原生会话引用", obj.get("status", ""), "")]
    if kind == "平台收据":
        return [
            (
                PurePosixPath(path).parent.name,
                "",
                "历史平台报告",
                "有收据" if obj.get("receipt") else "缺收据",
                "",
            )
        ]
    if kind == "平台操作":
        identity = obj.get("operation_id", "")
        state = obj.get("state", "")
        return [
            (
                identity,
                "",
                (
                    "待核查"
                    if state in ("unknown", "submitting", "submitted", "pending")
                    else "旧操作记录"
                ),
                state,
                (
                    ""
                    if identity == PurePosixPath(path).parent.name
                    else "路径与原操作 ID 不一致"
                ),
            )
        ]
    entries = obj.get("entries")
    if isinstance(entries, list):
        return [
            (
                (
                    r.get("id") or r.get("operation_id") or "",
                    r.get("url", ""),
                    "历史统计记录",
                    "旧口径",
                    "",
                )
                if isinstance(r, dict)
                else ("", "", "解析冲突", "", "统计条目格式异常")
            )
            for r in entries
        ]
    return [(path, "", "账号级统计快照", "旧口径", "")]


def indexed_files(db, batch, encoded, cursor):
    """Match exactly the committed prefix, including any resumable partial batch."""
    try:
        manifest = json.loads(encoded)["files"]
        expected = sorted(manifest.items())
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid legacy source manifest") from error
    files = db.execute(
        "SELECT path,sha,size FROM legacy_file WHERE batch=? ORDER BY path", (batch,)
    ).fetchall()
    if (
        digest(encoded.encode()) != batch
        or type(cursor) is not int
        or not 0 <= cursor <= len(expected)
        or [(path, sha) for path, sha, _ in files] != expected[:cursor]
    ):
        raise ValueError("Incomplete legacy file index")
    return files


def verify_original(path, sha, size):
    try:
        if (
            path.parent.is_symlink()
            or path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != size
        ):
            raise HTTPException(409, "源件或归档缺失、路径变化或字节数不符")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise HTTPException(409, "源件或归档摘要不符")
    except OSError as error:
        raise HTTPException(409, "源件或归档暂时无法读取") from error


UNCLAIMED = "旧数据无法证明经营账号归属"


# Batch IDs identify manifests. A claim belongs to a unique row of the exact
# original file, including for batches created before cross-batch inheritance.
CLAIMS = """
    SELECT f.path,f.sha,r.kind,r.original,min(r.owner) AS owner,
           min(r.claim_note) AS note,count(DISTINCT r.owner) AS owners
      FROM legacy_file f JOIN legacy_ref r USING(batch,path)
     WHERE r.owner IS NOT NULL
     GROUP BY f.path,f.sha,r.kind,r.original
"""
SCOPED_REFERENCES = f"""
    WITH claims AS ({CLAIMS}), refs AS (
        SELECT r.rowid AS seq,r.id,r.batch,r.path,r.kind,r.original,r.link,
               r.phase,r.state,r.reason,c.owner,
               CASE WHEN r.owner IS NULL THEN coalesce(c.note,'') ELSE r.claim_note END AS claim_note,
               f.sha,f.size,coalesce(c.owners,0)>1 AS conflict
          FROM legacy_ref r JOIN legacy_file f USING(batch,path)
          LEFT JOIN claims c ON c.path=f.path AND c.sha=f.sha
             AND c.kind=r.kind AND c.original=r.original
    ), files AS (
        SELECT path,sha,
               CASE WHEN count(owner)=count(*) AND min(owner)=max(owner) AND max(conflict)=0
                    THEN min(owner) END AS sole_owner,
               count(owner)=0 AS unclaimed
          FROM refs GROUP BY path,sha
    )
"""


class LegacyImport:
    def __init__(self, accounts):
        self.accounts = accounts
        self.blobs = accounts.root / "legacy-blobs"

    @contextmanager
    def db(self):
        with self.accounts.db() as db:
            db.executescript(
                """
              CREATE TABLE IF NOT EXISTS legacy_batch(id TEXT PRIMARY KEY, manifest TEXT NOT NULL, cursor INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS legacy_file(batch TEXT NOT NULL, path TEXT NOT NULL, sha TEXT NOT NULL, size INTEGER NOT NULL, PRIMARY KEY(batch,path));
              CREATE TABLE IF NOT EXISTS legacy_ref(id TEXT PRIMARY KEY,batch TEXT NOT NULL,path TEXT NOT NULL, kind TEXT NOT NULL, original TEXT NOT NULL, link TEXT NOT NULL, phase TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, owner TEXT, claim_note TEXT NOT NULL DEFAULT '');
              CREATE INDEX IF NOT EXISTS legacy_file_owners ON legacy_ref(batch,path,owner);
              CREATE INDEX IF NOT EXISTS legacy_lookup ON legacy_ref(path,original);
              CREATE INDEX IF NOT EXISTS legacy_source ON legacy_file(path,sha,batch);
            """
            )
            db.execute("BEGIN IMMEDIATE")
            yield db

    def source(self):
        configured = os.getenv("SUPERMARKETING_LEGACY_SNAPSHOT")
        if not configured:
            raise HTTPException(409, "尚未配置只读旧数据副本")
        source = Path(configured).resolve()
        try:
            spec_path = source / "legacy-source.json"
            if spec_path.is_symlink():
                raise ValueError
            manifest = json.loads(spec_path.read_text())
            if (
                manifest.get("version") != 1
                or not isinstance(manifest.get("files"), dict)
                or not manifest["files"]
            ):
                raise ValueError
            for path, sha in manifest["files"].items():
                reference_kind(path)
                if (
                    PurePosixPath(path).as_posix() != path
                    or not isinstance(sha, str)
                    or not re.fullmatch("[0-9a-f]{64}", sha)
                ):
                    raise ValueError
        except (ValueError, AttributeError, TypeError, OSError):
            raise HTTPException(422, "旧副本清单无效或不可读取") from None
        return source, manifest

    def start(self):
        _, manifest = self.source()
        encoded = json.dumps(manifest, sort_keys=True, ensure_ascii=False)
        batch = digest(encoded.encode())
        with self.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO legacy_batch VALUES(?,?,0)", (batch, encoded)
            )
        return self.status(batch)

    def status(self, batch=None):
        with self.db() as db:
            row = (
                db.execute("SELECT * FROM legacy_batch WHERE id=?", (batch,)).fetchone()
                if batch
                else db.execute(
                    "SELECT * FROM legacy_batch ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            )
            if not row:
                return None
            total = len(json.loads(row["manifest"])["files"])
            return {
                "batch": row["id"],
                "watermark": row["cursor"],
                "files": total,
                "complete": row["cursor"] == total,
                "records": db.execute(
                    "SELECT count(*) FROM legacy_ref WHERE batch=?", (row["id"],)
                ).fetchone()[0],
            }

    def copy_file(self, source, path, expected):
        current = source
        for component in PurePosixPath(path).parts:
            current = current / component
            if current.is_symlink():
                raise HTTPException(409, "旧副本含符号链接，水位保持原处")
        if not current.is_file():
            raise HTTPException(409, "旧来源文件缺失，水位保持原处")
        self.blobs.mkdir(mode=0o700, parents=True, exist_ok=True)
        dest = self.blobs / expected
        with tempfile.NamedTemporaryFile(dir=self.blobs, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            sha = hashlib.sha256()
            size = 0
            with current.open("rb") as src, temp_path.open("wb") as out:
                while chunk := src.read(1024 * 1024):
                    sha.update(chunk)
                    size += len(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if sha.hexdigest() != expected:
                raise HTTPException(409, "旧来源文件摘要不符，水位保持原处")
            if dest.exists():
                with dest.open("rb") as archived:
                    if hashlib.file_digest(archived, "sha256").hexdigest() != expected:
                        raise HTTPException(409, "已归档原件损坏，水位保持原处")
            else:
                temp_path.chmod(0o400)
                os.replace(temp_path, dest)
            return dest, size
        finally:
            temp_path.unlink(missing_ok=True)

    def step(self, batch, limit):
        source, manifest = self.source()
        with self.db() as db:
            found = db.execute(
                "SELECT * FROM legacy_batch WHERE id=?", (batch,)
            ).fetchone()
            if not found or json.loads(found["manifest"]) != manifest:
                raise HTTPException(409, "当前副本与冻结批次不同")
        paths = sorted(manifest["files"])
        for _ in range(limit):
            with self.db() as db:
                cursor = db.execute(
                    "SELECT cursor FROM legacy_batch WHERE id=?", (batch,)
                ).fetchone()[0]
                if cursor == len(paths):
                    break
                path = paths[cursor]
                sha = manifest["files"][path]
                kind = reference_kind(path)
                dest, size = self.copy_file(source, path, sha)
                rows = parse_rows(
                    kind,
                    path,
                    (
                        b""
                        if kind in ("画像", "项目文件", "项目清单", "人工稿包")
                        else dest.read_bytes()
                    ),
                )
                db.execute(
                    "INSERT INTO legacy_file VALUES(?,?,?,?)", (batch, path, sha, size)
                )
                inherited = {
                    row["original"]: (row["owner"], row["note"])
                    for row in db.execute(
                        f"SELECT * FROM ({CLAIMS}) WHERE path=? AND sha=? AND kind=? AND owners=1",
                        (path, sha, kind),
                    )
                }
                counts = {}
                for original, *_ in rows:
                    counts[str(original)] = counts.get(str(original), 0) + 1
                for index, (orig, link, phase, state, reason) in enumerate(rows):
                    orig = str(orig or "")
                    if not orig:
                        reason = reason or "缺旧记录 ID"
                    elif counts.get(orig, 0) > 1:
                        reason = reason or "同源旧 ID 重复"
                    ref = digest(
                        json.dumps([batch, path, index], ensure_ascii=False).encode()
                    )
                    owner, note = inherited.get(orig, (None, "")) if not reason else (None, "")
                    db.execute(
                        """INSERT INTO legacy_ref(id,batch,path,kind,original,link,phase,state,reason,owner,claim_note)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            ref,
                            batch,
                            path,
                            kind,
                            orig,
                            str(link or ""),
                            phase,
                            str(state or ""),
                            reason or UNCLAIMED,
                            owner,
                            note,
                        ),
                    )
                db.execute(
                    "UPDATE legacy_batch SET cursor=cursor+1 WHERE id=?", (batch,)
                )
        return self.status(batch)

    def audit(self, batch):
        source, manifest = self.source()
        with self.db() as db:
            row = db.execute(
                "SELECT manifest,cursor FROM legacy_batch WHERE id=?", (batch,)
            ).fetchone()
            if (
                not row
                or json.loads(row["manifest"]) != manifest
                or row["cursor"] != len(manifest["files"])
            ):
                raise HTTPException(409, "请先完成当前副本的导入")
            try:
                files = indexed_files(db, batch, row["manifest"], row["cursor"])
            except ValueError as error:
                raise HTTPException(409, "归档索引与冻结清单不一致") from error
            for path, sha, size in files:
                old = source / path
                if not old.resolve().is_relative_to(source):
                    raise HTTPException(409, "旧来源路径已变化")
                verify_original(old, sha, size)
                verify_original(self.blobs / sha, sha, size)
            return {
                "verified": len(files),
                "files": len(manifest["files"]),
                "records": db.execute(
                    "SELECT count(*) FROM legacy_ref WHERE batch=?", (batch,)
                ).fetchone()[0],
            }

    def listing(self, q, offset, active):
        with self.db() as db:
            needle = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = db.execute(
                SCOPED_REFERENCES + """
                SELECT r.*,f.sole_owner=? AS downloadable FROM refs r JOIN files f USING(path,sha)
                 WHERE NOT r.conflict AND (r.owner IS NULL OR r.owner=?)
                   AND (r.original LIKE ? ESCAPE '\\' OR r.path LIKE ? ESCAPE '\\' OR r.link LIKE ? ESCAPE '\\')
                 ORDER BY r.seq LIMIT 101 OFFSET ?""",
                (active, active, *([f"%{needle}%"] * 3), offset),
            ).fetchall()
            items = []
            for row in rows[:100]:
                item = dict(row)
                del item["seq"], item["conflict"]
                item["canClaim"] = not item["owner"] and item["reason"] == UNCLAIMED
                item["canDownload"] = bool(item.pop("downloadable"))
                items.append(item)
            return {"items": items, "more": len(rows) > 100}

    def claim(self, ref, account, note):
        if not account or not note.strip():
            raise HTTPException(422, "认领需要当前账号与归属说明")
        with self.db() as db:
            row = db.execute(
                SCOPED_REFERENCES + "SELECT * FROM refs WHERE id=?", (ref,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "历史记录不存在")
            if row["conflict"] or row["owner"] and row["owner"] != account:
                raise HTTPException(409, "历史记录已由另一账号认领")
            if row["reason"] != UNCLAIMED:
                raise HTTPException(409, "请先核查原始记录冲突")
            db.execute(
                """UPDATE legacy_ref SET owner=?,claim_note=?
                    WHERE path=? AND original=? AND kind=? AND reason=?
                      AND batch IN (SELECT batch FROM legacy_file WHERE path=? AND sha=?)
                      AND (owner IS NULL OR id=?)""",
                (account, note.strip(), row["path"], row["original"], row["kind"],
                 UNCLAIMED, row["path"], row["sha"], ref),
            )
            return {"id": ref, "owner": account, "automaticUse": False}

    def original(self, ref, active):
        with self.db() as db:
            row = db.execute(
                SCOPED_REFERENCES + """
                SELECT r.*,f.sole_owner,f.unclaimed FROM refs r JOIN files f USING(path,sha)
                 WHERE r.id=? AND NOT r.conflict""",
                (ref,),
            ).fetchone()
            if not row or row["owner"] and row["owner"] != active:
                raise HTTPException(404, "当前账号无法读取这条历史")
            # Only local recovery can inspect an entirely unclaimed file without an account.
            if (active is None and not row["unclaimed"]) or (active is not None and row["sole_owner"] != active):
                raise HTTPException(403, "原文件另含其他账号或归属未明的历史，仅可查看本条摘要")
            path = self.blobs / row["sha"]
            name = PurePosixPath(row["path"]).name
        verify_original(path, row["sha"], row["size"])
        return path, name
