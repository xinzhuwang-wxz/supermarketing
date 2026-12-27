"""Immutable content addressed objects on an administrator-provided shared mount."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from fastapi import HTTPException


class MountedObjects:
    """Never replace a digest, including when the existing object is damaged."""

    def __init__(self, root):
        self.root = Path(root)
        if not self.root.is_absolute():
            raise HTTPException(503, "请配置共享对象目录的绝对路径。")

    @contextmanager
    def directory(self):
        try:
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise HTTPException(503, "共享对象目录不可用，请恢复原存储后重试。") from None
        try:
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def check_key(digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise HTTPException(409, "原对象摘要格式不正确。")

    @staticmethod
    def read_object(directory, digest, size):
        fd = os.open(digest, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                raise HTTPException(409, "共享对象的原始大小不匹配。")
            data = stream.read(size + 1)
        if len(data) != size or sha256(data).hexdigest() != digest:
            raise HTTPException(409, "共享对象的原始摘要不匹配。")
        return data

    def read(self, digest, size):
        self.check_key(digest)
        if type(size) is not int or size < 0:
            raise HTTPException(409, "原对象大小记录不可用。")
        with self.directory() as directory:
            try:
                return self.read_object(directory, digest, size)
            except OSError:
                raise HTTPException(503, "共享原对象不可读，请恢复原存储后重试。") from None

    def put(self, digest, content):
        self.check_key(digest)
        if sha256(content).hexdigest() != digest:
            raise HTTPException(409, "待存对象与声明的原始摘要不一致。")
        temporary = f".staged-{uuid4().hex}"
        with self.directory() as directory:
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                    try:
                        os.link(temporary, digest, src_dir_fd=directory, dst_dir_fd=directory,
                                follow_symlinks=False)
                    except FileExistsError:
                        self.read_object(directory, digest, len(content))
                    os.fsync(directory)
                finally:
                    os.unlink(temporary, dir_fd=directory)
            except OSError:
                raise HTTPException(503, "共享原对象无法持久保存，请恢复原存储后重试。") from None


def create_references(db):
    db.execute("""CREATE TABLE IF NOT EXISTS shared_object_ref(
        collection TEXT NOT NULL, digest TEXT NOT NULL, size INTEGER NOT NULL,
        PRIMARY KEY(collection,digest))""")


def mounted():
    root = os.environ.get("SUPERMARKETING_SHARED_OBJECT_DIR")
    return None if root is None else MountedObjects(root)


def reference(db, collection, digest):
    return db.execute(
        "SELECT size FROM shared_object_ref WHERE collection=? AND digest=?", (collection, digest),
    ).fetchone()


def store_blob(db, collection, digest, content):
    # The two callers supply fixed, internal SQLite table names.
    if collection not in ("blob", "creative_blob"):
        raise ValueError("Unknown object collection")
    if sha256(content).hexdigest() != digest:
        raise HTTPException(409, "待存对象与声明的原始摘要不匹配。")
    exists = db.execute(f"SELECT 1 FROM {collection} WHERE digest=?", (digest,)).fetchone()
    if exists:
        # Reuse only bytes that are still readable at their recorded location.
        load_blob(db, collection, digest)
        return
    if reference(db, collection, digest) is not None:
        raise HTTPException(409, "共享对象缺少原始登记，请先恢复。")
    shared = mounted()
    if shared is None:
        db.execute(f"INSERT INTO {collection} VALUES(?,?)", (digest, content))
    else:
        shared.put(digest, content)
        db.execute(f"INSERT INTO {collection} VALUES(?,?)", (digest, b""))
        db.execute("INSERT INTO shared_object_ref VALUES(?,?,?)", (collection, digest, len(content)))


def load_blob(db, collection, digest, inline=None):
    if collection not in ("blob", "creative_blob"):
        raise ValueError("Unknown object collection")
    ref = reference(db, collection, digest)
    if ref is not None:
        shared = mounted()
        if shared is None:
            raise HTTPException(503, "请配置原共享对象目录后重试。")
        return shared.read(digest, ref[0])
    if inline is None:
        row = db.execute(f"SELECT content FROM {collection} WHERE digest=?", (digest,)).fetchone()
        if row is None:
            raise HTTPException(409, "原对象记录不可用。")
        inline = row[0]
    if sha256(inline).hexdigest() != digest:
        raise HTTPException(409, "原对象摘要不匹配。")
    return inline
