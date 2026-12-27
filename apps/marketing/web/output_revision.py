"""Delete a library object only at its confirmed revision."""

import os
from pathlib import Path
import shutil
import uuid

from fastapi import HTTPException

from easel.output_revision import revision


def remove(path: Path, relative: str, expected: str | None) -> None:
    """Claim by rename and check again. A new object at the old name is never removed."""
    conflict = "文件或目录内容已变化，请刷新内容库并重新核对。"
    if not expected:
        raise HTTPException(428, "缺少浏览时的文件版本，请刷新内容库并重新核对。")
    if revision(path, relative) != expected:
        raise HTTPException(409, conflict)
    token = uuid.uuid4().hex
    staged = path.with_name(".delete-" + token)
    path.rename(staged)
    try:
        if revision(staged, relative) != expected:
            raise HTTPException(409, conflict)
        if staged.is_dir():
            shutil.rmtree(staged)
        else:
            staged.unlink()
    except (OSError, HTTPException):
        # A writer may already have recreated the public path. Keep both objects.
        if os.path.lexists(staged):
            try:
                if staged.is_dir() and not staged.is_symlink():
                    if os.path.lexists(path):
                        raise FileExistsError()
                    staged.rename(path)
                else:
                    os.link(staged, path, follow_symlinks=False)
                    staged.unlink()
            except OSError:
                rescued = path.with_name("删除中断-" + token)
                staged.rename(rescued)
                raise HTTPException(409, f"原路径已变化，请在同级目录核对「{rescued.name}」。") from None
        raise
