"""Account-private PDF originals, isolated from publishing uploads."""

from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from .manuscripts import Manuscripts
from .output_library import output_grants
from .recovery import RestoredOutputsUnavailable


def import_pdf(service, upload, scope):
    import pymupdf

    def check():
        try:
            service.store.require_outputs()
        except RestoredOutputsUnavailable as error:
            raise HTTPException(503, str(error)) from error
        owner = service.library.selected()
        if not owner or scope != f"{owner['accountId']}_{owner['bindingGeneration']}":
            raise HTTPException(409, "请在所选经营账号中导入论文")
        return owner

    check()
    name = upload.filename or ""
    if (not name.lower().endswith(".pdf") or name.startswith((".", "_"))
            or not name.isprintable() or len(name.encode()) > 160
            or Path(name).name != name or "\\" in name or ":" in name):
        raise HTTPException(422, "请使用简短有效的 PDF 文件名")
    limit = 50 * 1024 * 1024
    raw = upload.file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(413, "论文超过 50 MB")
    try:
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            if not doc.is_pdf or doc.needs_pass or not doc.page_count:
                raise ValueError
    except (ValueError, RuntimeError, pymupdf.FileDataError) as exc:
        raise HTTPException(422, "请提供可读取、未加密的 PDF 原件") from exc
    root = service.store.outputs
    digest = sha256(raw).hexdigest()
    folder = "论文-" + sha256((scope + "/" + name + "/" + digest).encode()).hexdigest()[:24]
    project = root / folder
    path = folder + "/" + name
    with Manuscripts(root).media_lock():
        owner = check()
        if os.path.lexists(project):
            if project.is_symlink() or sha256(service.admit(path).read_bytes()).hexdigest() != digest:
                raise HTTPException(409, "原件已变化，请核对内容库")
        else:
            with TemporaryDirectory(prefix=".paper-", dir=root) as stage:
                (Path(stage) / name).write_bytes(raw)
                with output_grants(service.library, service.library.request, owner, {path: digest}):
                    Path(stage).rename(project)
    return {"files": [{"path": path}]}
