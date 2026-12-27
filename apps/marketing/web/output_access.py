"""Reader admission for library files and narrow, independently owned media exceptions."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import zipfile

from fastapi import HTTPException, Request, Response

from easel.manual_publish import PLATFORMS, verify_package_receipt
from easel.output_lineage import protect
from easel.output_library import (
    OutputLibrary, _DENIED, _parts, _regular, _require_account, _verified_owner, _viewer,
    copy_reserved as copy_reserved, library_file, output_grants,
    register_render as register_render, require_art_owner,
    require_author_media as require_author_media, require_export_media as require_export_media,
    selected_owner,
)

_ATTACHMENT = "请从原会话的附件列表重新下载。"
_UPLOAD_COOKIE = "sm_upload_reader"


def reserve_dialog_project(web, request):
    """Reserve a server-minted namespace before tools can produce files, including unlisted sidecars."""
    owner = selected_owner(web, request)
    if not owner:
        return owner, ""
    project = "对话文件-" + secrets.token_hex(12)
    if os.path.lexists(web.OUTPUTS_DIR / project):
        raise HTTPException(409, "创作目录已存在，请重新分配")
    with output_grants(web, request, owner, {project + "/": None}):
        pass
    return owner, project


def record_dialog_files(web, request, owner, project, presented, started):
    """Only a native presentation event can introduce a file outside our reserved directory."""
    files, uncertain = {}, {}
    for relative in presented:
        try:
            path = library_file(web.OUTPUTS_DIR, relative)
            info = path.stat()
            created = getattr(info, "st_birthtime_ns", None)
            reserved = relative.split("/")[0] == project
            if not reserved:
                # An existing shared file can legitimately be mentioned, but not reclassified.
                # ctime is not a creation time on POSIX.
                if (created if created is not None else info.st_ctime_ns) < started:
                    continue
                if _verified_owner(web, request, relative, path, verify_bytes=False, author=owner):
                    continue
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            after = path.stat()
            if not os.path.samestat(info, after) or info.st_mtime_ns != after.st_mtime_ns:
                uncertain[relative] = digest
            elif not reserved and created is None:
                uncertain[relative] = digest
            else:
                files[relative] = digest
        except (OSError, HTTPException):
            continue
    if uncertain:
        with output_grants(web, request, {"unverified": True}, uncertain):
            pass
    if files:
        with output_grants(web, request, owner, files):
            pass


def visible_tree(web, request, nodes):
    """Keep only readable paths. Never leak another owner's names via the project header."""
    hidden = 0
    def visit(node):
        nonlocal hidden
        before = hidden
        relative = node["path"]
        if node["type"] == "file":
            try:
                # get_output_tree already rejected symlinks and non-regular files.
                # Recheck every path component and the actual bytes on file access.
                if any(p.startswith((".", "_")) for p in _parts(relative)):
                    raise HTTPException(403, _DENIED)
                file = web.OUTPUTS_DIR / relative
                require_art_owner(web, request, relative, file, verify_bytes=False)
            except HTTPException as error:
                if error.status_code in (403, 404, 409):
                    hidden += 1
                    return None
                raise
            return node
        original = node["children"]
        children = [item for child in original if (item := visit(child))]
        if not children and original:
            return None
        node["children"] = children
        node["fileCount"] = sum(c.get("fileCount", 1) for c in children)
        if children:
            node["mtime"] = max(c["mtime"] for c in children)
        meta = node.get("meta")
        if meta:
            visible = set()
            def collect(rows):
                for row in rows:
                    visible.add(row["path"])
                    collect(row.get("children", ()))
            collect(children)
            if hidden != before or (meta.get("cover") and meta["cover"] not in visible):
                node.pop("meta")
            else:
                meta["deliverablePaths"] = [p for p in meta.get("deliverablePaths", []) if p in visible]
                if "deliverables" in meta:
                    meta["deliverables"] = [p for p in meta["deliverables"] if relative + "/" + p in visible]
        if re.fullmatch(r"对话文件-[a-f0-9]{24}", relative):
            first = next((c["name"] for c in children if c["type"] == "file"), None)
            node.setdefault("meta", {}).setdefault("title", Path(first).stem if first else "对话文件")
        return node

    return [row for node in nodes if (row := visit(node)) and row["fileCount"]]


def require_deletion(web, request, relative, full):
    _parts(relative)
    if any(part.startswith((".", "_")) for part in relative.split("/")):
        raise HTTPException(403, _DENIED)
    for file in (full.rglob("*") if full.is_dir() else [full]):
        if file.is_symlink():
            raise HTTPException(409, "目录中包含链接，请核对后再删除")
        if not file.is_file():
            continue
        name = file.relative_to(web.OUTPUTS_DIR.resolve()).as_posix()
        if file.name == ".easel.json" and full.is_dir():
            continue
        path = library_file(web.OUTPUTS_DIR, name, allow_root_media=True, allow_root_document=True)
        require_art_owner(web, request, name, path)
    protect(web.OUTPUTS_DIR, relative)


def grant_upload(web, request: Request, response: Response, saved: list[dict]) -> None:
    """Bind only this upload batch to its browser, original bytes and account."""
    account = _viewer(web, request)
    generation = (
        web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"] if account else None
    )
    folder = Path(saved[0]["path"]).parent
    token = secrets.token_urlsafe(32)
    manifest = dict(
        account=account,
        generation=generation,
        reader=hashlib.sha256(token.encode()).hexdigest(),
        files={item["path"]: item["sha256"] for item in saved},
    )
    target = web.OUTPUTS_DIR / folder / ".upload-access.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream)
    response.set_cookie(
        _UPLOAD_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        path="/api/media/" + folder.as_posix() + "/",
    )


def attachment(web, request, relative, *, session=None, reference=None):
    """Historical downloads must present the original session and attachment reference."""
    parts = _parts(relative)
    if (
        len(parts) != 4
        or parts[0] != "_inbox"
        or parts[-1].startswith(".")
        or Path(parts[-1]).suffix.lower() not in web.UPLOAD_EXTS
    ):
        raise HTTPException(403, _ATTACHMENT)
    if session:
        scope = web._attachment_scope(session)
        if (
            parts[1] != scope
            or not reference
            or reference.id != web._attachment_id(scope, relative)
        ):
            raise HTTPException(403, _ATTACHMENT)
    elif not request.cookies.get(_UPLOAD_COOKIE):
        raise HTTPException(403, _ATTACHMENT)
    path = _regular(web.OUTPUTS_DIR, relative)
    marker = path.parent / ".upload-access.json"
    expected = reference.sha256 if reference else None
    try:
        if os.path.lexists(marker):
            if marker.is_symlink() or marker.stat().st_size > 1024 * 1024:
                raise ValueError
            grant = json.loads(marker.read_text(encoding="utf-8"))
            _require_account(
                web, request, grant["account"], generation=grant["generation"]
            )
            if not session:
                token = request.cookies[_UPLOAD_COOKIE]
                if not secrets.compare_digest(
                    hashlib.sha256(token.encode()).hexdigest(), grant["reader"]
                ):
                    raise ValueError
            digest = grant["files"][relative]
            if expected and digest != expected:
                raise ValueError
            expected = digest
        elif not session:
            raise ValueError
        if expected:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise HTTPException(409, "原附件已变化，请重新核对。")
        return path
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(403, _ATTACHMENT) from None


def variant_generation(variant):
    """Resolve only generations explicitly pinned to this variant's exact owner."""
    contract = variant.get("generationContract") or {}
    values = [variant.get("editorialGeneration"), variant.get("publishTargetGeneration")]
    if contract.get("accountId") == variant.get("accountId") and contract.get("platform") == variant.get("platform"):
        values.append(contract.get("bindingGeneration"))
    generations = [v for v in values if v is not None]
    if any(type(v) is not int or v < 0 for v in generations) or len(set(generations)) > 1:
        raise HTTPException(409, "稿件绑定记录不一致，请核对原版本。")
    return generations[0] if generations else None


def _package(web, request, relative, platform):
    if platform not in PLATFORMS:
        raise HTTPException(403, _DENIED)
    path = _regular(web.OUTPUTS_DIR, relative)
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.namelist()
            if len(entries) != len(set(entries)) or not {
                "title.txt",
                "body.txt",
                "manifest.json",
            } <= set(entries):
                raise ValueError
            manifest = archive.getinfo("manifest.json")
            if manifest.file_size > 1024 * 1024:
                raise ValueError
            data = json.loads(archive.read(manifest))
        if (
            data["platform"] != platform
            or data["reviewed"] is not True
            or data["status"] != "ready_for_manual_submission"
        ):
            raise ValueError
        verify_package_receipt(path, data)
        account = data.get("accountId", "")
        generation = data.get("bindingGeneration")
        if not isinstance(account, str) or "bindingGeneration" in data and (
            not account or type(generation) is not int or generation < 0
        ):
            raise ValueError
        # Older named ZIPs may have no generation in the manifest. A saved
        # studio link can supply the original scope. Never infer it from today's account.
        api = web.manuscripts.ManuscriptAPI(web)
        with api._store() as store:
            for item in store.list():
                for variant in item["variants"]:
                    if variant.get("packagePath") != relative:
                        continue
                    api._require_owner(item, request, history=True)
                    if variant.get("accountId", "") != account or variant.get("platform") != platform:
                        raise ValueError
                    if account:
                        original = variant_generation(variant)
                        if original is not None:
                            if generation is not None and original != generation:
                                raise ValueError
                            generation = original
        if account and generation is None:
            raise HTTPException(403, "旧交接包缺少原绑定代次，原件已保留。请恢复对应工作室记录或在原稿重新审核导出。")
        _require_account(web, request, account, platform=platform, generation=generation)
        return path
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, zipfile.BadZipFile):
        raise HTTPException(403, "交付包无法核对，请从原稿工作室重新导出。") from None


def media_file(web, request: Request, relative: str) -> Path:
    web._require_restored_outputs()
    if relative.startswith("_inbox/"):
        return attachment(web, request, relative)
    package = re.fullmatch(
        r"_publish/manual/easel-([a-z0-9-]+)-[a-f0-9]{12}\.zip", relative
    )
    if package:
        return _package(web, request, relative, package[1])
    qr = re.fullmatch(r"_login/([a-z0-9-]+)\.png", relative)
    if qr:
        platform = qr[1]
        if platform not in web.LOGIN_RUNNERS and platform != "wechat-oa-mp":
            raise HTTPException(403, _DENIED)
        proc = web.LOGIN_PROCESSES.get(platform)
        if (
            proc is None
            or proc.poll() is not None
            or web.LOGIN_DIR.resolve() != web.OUTPUTS_DIR.resolve() / "_login"
        ):
            raise HTTPException(403, "二维码已失效，请重新打开登录。")
        state = (
            web._mp_login_status()
            if platform == "wechat-oa-mp"
            else web._login_status(platform)
        )
        if state.get("qr") != relative or str(
            state.get("qrTs")
        ) != request.query_params.get("v"):
            raise HTTPException(403, "二维码已变化，请重新打开登录。")
        return _regular(web.OUTPUTS_DIR, relative)
    return OutputLibrary(web.OUTPUTS_DIR, web.OPERATING_ACCOUNTS, request=request).admit(relative)
