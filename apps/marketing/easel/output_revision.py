"""Bind a destructive library action to the object and complete tree seen by its reader."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat



def _file_digest(path: Path, before: os.stat_result) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before, actual):
            raise OSError("Changed output")
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision(path: Path, relative: str, node: dict | None = None) -> str | None:
    """Hash hidden members too, without exposing their names or following links."""
    try:
        record = path.lstat()
        identity = [relative, record.st_dev, record.st_ino, record.st_mtime_ns, record.st_mode]
        if stat.S_ISREG(record.st_mode):
            if node is not None and (node["type"] != "file" or node["size"] != record.st_size
                                     or node["mtime"] != int(record.st_mtime)):
                return None
            identity.append(_file_digest(path, record))
        elif stat.S_ISDIR(record.st_mode):
            if node is not None and node["type"] != "dir":
                return None
            children = {child["name"]: child for child in node["children"]} if node is not None else {}
            complete = True
            hidden = 0
            for child in sorted(path.iterdir()):
                visible = children.pop(child.name, None)
                if child.name.startswith("."):
                    hidden += 1
                elif node is not None and visible is None:
                    complete = False
                digest = revision(child, f"{relative}/{child.name}", visible)
                if not digest:
                    complete = False
                identity.append(digest)
                if visible:
                    hidden += visible.get("hiddenEntries", 0)
            if children or not complete:
                return None
            if node is not None and hidden:
                node["hiddenEntries"] = hidden
        else:
            return None
        after = path.lstat()
        if (not os.path.samestat(record, after) or record.st_mtime_ns != after.st_mtime_ns
                or record.st_ctime_ns != after.st_ctime_ns or record.st_size != after.st_size):
            return None
        digest = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
        if node is not None:
            node["deleteRevision"] = digest
        return digest
    except (OSError, RecursionError):
        return None
