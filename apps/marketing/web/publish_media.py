"""Immutable copies of library media for browser review and publication runners."""

from __future__ import annotations

from hashlib import sha256, file_digest
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from web.output_access import library_file, require_art_owner

CHANGED = "媒体内容已变化或无法核验，未提交。请重新选择并核对图片或视频。"


class ReviewMedia(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    media: list[str] = Field(min_length=1, max_length=32)
    mediaHashes: list[str] | None = Field(default=None, max_length=32)


def source(web, relative: str, request) -> Path:
    path = library_file(web.OUTPUTS_DIR, relative, allow_root_media=True)
    require_art_owner(web, request, relative, path)
    if (
        path.suffix.lower() not in web.IMAGE_EXTS | web.VIDEO_EXTS
        or path.suffix.lower() == ".svg"
    ):
        raise HTTPException(422, "请选择内容库中的图片或视频")
    return path


def _folder(directory: Path) -> Path:
    folder = directory / "checked-media"
    if directory.is_symlink() or folder.is_symlink():
        raise HTTPException(409, CHANGED)
    return folder


def _copy_path(directory: Path, relative: str, digest: str) -> Path:
    folder = _folder(directory)
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise HTTPException(409, CHANGED)
    key = sha256((relative + "\0" + digest).encode()).hexdigest()
    return folder / (key + Path(relative).suffix.lower())


def verify(directory: Path, relative: str, digest: str) -> Path:
    path = _copy_path(directory, relative, digest)
    try:
        if path.is_symlink() or not path.is_file():
            raise HTTPException(409, CHANGED)
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise HTTPException(409, CHANGED)
        return path
    except OSError:
        raise HTTPException(409, CHANGED) from None


def freeze(
    web, media: list[str], expected: list[str] | None, request
) -> tuple[list[Path], list[str]]:
    """Hash the bytes being copied, then atomically expose only a complete, verified copy."""
    web._require_restored_outputs()
    if len(media) != len(set(media)) or (
        expected is not None and len(media) != len(expected)
    ):
        raise HTTPException(422, "媒体清单或核对摘要不完整，请重新选择素材")
    copies, hashes = [], []
    for index, name in enumerate(media):
        path = source(web, name, request)
        folder = _folder(web.PUBLISH_DIR)
        staged = None
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("rb") as original:
                before = os.fstat(original.fileno())
                if not before.st_size:
                    raise HTTPException(422, "选中的媒体文件为空")
                if (
                    expected is not None
                    and _copy_path(web.PUBLISH_DIR, name, expected[index]).exists()
                ):
                    # Rechecking a large video must not create another full-sized file.
                    digest = file_digest(original, "sha256").hexdigest()
                else:
                    with tempfile.NamedTemporaryFile(
                        dir=folder, delete=False
                    ) as target:
                        staged = Path(target.name)
                        checksum = sha256()
                        while block := original.read(1024 * 1024):
                            checksum.update(block)
                            target.write(block)
                        digest = checksum.hexdigest()
                after = source(web, name, request).stat()
                if (
                    expected is not None
                    and expected[index] != digest
                    or not os.path.samestat(before, after)
                    or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                ):
                    raise HTTPException(409, CHANGED)
            web._require_restored_outputs()
            copy = _copy_path(web.PUBLISH_DIR, name, digest)
            if staged is not None and not copy.exists():
                if os.name != "nt":
                    staged.chmod(0o400)
                try:
                    os.link(staged, copy)
                except FileExistsError:
                    # Another tab may have finished the same snapshot first.
                    verify(web.PUBLISH_DIR, name, digest)
            else:
                verify(web.PUBLISH_DIR, name, digest)
            copies.append(copy)
            hashes.append(digest)
        except OSError:
            raise HTTPException(
                503, "无法建立或读取媒体核对副本，未提交。请检查内容库和可用空间。"
            ) from None
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
    return copies, hashes


def check_runner(root: Path, directory: Path, payload: dict):
    """Repeat the comparison under the runner lease after any queue or account wait."""
    media, hashes = payload.get("media") or [], payload.get("mediaHashes") or []
    if len(media) != len(hashes):
        raise HTTPException(409, CHANGED)
    for name, digest in zip(media, hashes, strict=True):
        try:
            original = library_file(root, name, allow_root_media=True)
            with original.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise HTTPException(409, CHANGED)
        except OSError:
            raise HTTPException(409, CHANGED) from None
        verify(directory, name, digest)


def check_inline(markup: str, images: list[str]):
    """WeChat's converter must not introduce another local upload from free-form Markdown."""
    allowed = set(images[1:])
    for src in re.findall(
        r"""<img\b[^>]*?\ssrc=["']([^"']+)["']""", markup, flags=re.I
    ):
        if src.startswith(("https://", "http://")) and "/api/media/" not in src:
            continue
        if unquote(src) not in allowed or "/api/media/" in unquote(src):
            raise HTTPException(
                422, "公众号正文含未核对的本地配图，请移除图片引用并通过媒体附件选择"
            )
