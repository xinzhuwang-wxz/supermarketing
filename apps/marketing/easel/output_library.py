"""Library paths, ownership grants and source verification for readers and workers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat

from fastapi import HTTPException

from . import operating_accounts_api, sku_library
from .operating_accounts import AccountDirectory
from .manuscripts import Manuscripts, Missing
from .output_lineage import parent_reference
from .dispatch_authority import has_table, readonly
from .media_ownership import path_key as _path_key, require_owner, require_output_owner
from .manual_publish import MEDIA_EXTENSIONS, PLATFORMS

_MISSING_RECEIPT = "无法核对原制作回执。请从原实例恢复对应的经营记录，或从已获授权的原件重新导入。"
_DENIED = "系统记录或私有文件请从原业务页面查看。"


def _parts(relative: str) -> list[str]:
    parts = relative.split("/")
    if (
        "\\" in relative
        or ":" in relative
        or any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in parts)
        or any(ord(c) < 32 for c in relative)
    ):
        raise HTTPException(403, _DENIED)
    return parts


def _regular(root: Path, relative: str) -> Path:
    path = root.resolve()
    try:
        for part in _parts(relative):
            path = path / part
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise HTTPException(403, _DENIED)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise HTTPException(404, "文件不存在")
        if info.st_nlink != 1 or path.resolve() != path:
            raise HTTPException(403, _DENIED)
        return path
    except (NotADirectoryError, FileNotFoundError):
        raise HTTPException(404, "文件不存在") from None
    except (OSError, RuntimeError):
        raise HTTPException(403, _DENIED) from None


def library_file(
    root: Path, relative: str, *, allow_root_media=False, allow_root_document=False
) -> Path:
    """No system objects may be read by a general file or publishing route."""
    parts = _parts(relative)
    if parts[0].casefold() in {"analytics", "wechat"} or any(
        part.startswith((".", "_")) for part in parts
    ):
        raise HTTPException(403, _DENIED)
    suffix = Path(relative).suffix.casefold()
    if len(parts) == 1 and not (
        allow_root_media
        and suffix in MEDIA_EXTENSIONS
        or allow_root_document
        and suffix in {".md", ".markdown", ".txt", ".zip", ".pdf"}
    ):
        raise HTTPException(403, _DENIED)
    return _regular(root, relative)


def _viewer(library, request):
    if request is None or not request.cookies.get(operating_accounts_api.cookie):
        return ""
    account = operating_accounts_api.selected_account(library.OPERATING_ACCOUNTS, request)
    if not account:
        raise HTTPException(403, "经营账号已变化，请重新选择。")
    return account


def _require_account(library, request, account, *, generation=None, platform=None):
    if account in (None, ""):
        return
    if not isinstance(account, str):
        raise HTTPException(403, _DENIED)
    if _viewer(library, request) != account:
        raise HTTPException(403, "请切换到原经营账号后再查看。")
    current = library.OPERATING_ACCOUNTS.get(account)
    actual = current["bindingGeneration"]
    if (generation is not None and actual != generation) or (
        platform and current["platform"] != platform
    ):
        raise HTTPException(403, "账号绑定已变化，请核对原记录。")
    if (
        current["bound"]
        and "identity"
        not in library.OPERATING_ACCOUNTS.binding_status(account, actual)["actions"]
    ):
        raise HTTPException(403, "账号授权不可用，请核对绑定。")


def register_render(library, project, ready, scope):
    """Record all derivatives before renaming a staged project into the library."""
    files = {}
    for path in ready.iterdir():
        with path.open("rb") as stream:
            files[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    with library.OPERATING_ACCOUNTS.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS manuscript_render (
            project TEXT PRIMARY KEY, scope TEXT NOT NULL, files TEXT NOT NULL)""")
        db.execute("INSERT INTO manuscript_render VALUES(?,?,?)",
                   (project, json.dumps(scope), json.dumps(files)))


def require_art_owner(
    library, request, relative: str, path: Path, *, verify_bytes=True
) -> str | None:
    """A named illustration is not a shared library asset even when its path is known."""
    return _verified_owner(library, request, relative, path, verify_bytes=verify_bytes)


def require_author_media(library, account, media):
    """A scheduled run uses its guarded, server-loaded account instead of a browser cookie."""
    key, generation = account["accountId"], account["bindingGeneration"]
    if account["bound"] and "identity" not in library.OPERATING_ACCOUNTS.binding_status(key, generation)["actions"]:
        raise HTTPException(403, "账号授权不可用，请核对绑定")
    for relative in dict.fromkeys(media):
        path = library_file(library.OUTPUTS_DIR, relative, allow_root_media=True)
        _verified_owner(library, None, relative, path, verify_bytes=True, author=account)


def selected_owner(library, request):
    key = _viewer(library, request)
    if not key:
        return {}
    current = library.OPERATING_ACCOUNTS.get(key)
    owner = {k: current[k] for k in ("accountId", "platform", "bindingGeneration")}
    require_owner(library.OPERATING_ACCOUNTS, owner, key)
    return owner


def copy_reserved(library, request, relative):
    return _path_key(relative) in _owner_index(library, request)


def _owner_index(library, request):
    state = getattr(request, "state", None)
    index = getattr(state, "library_owners", None)
    if index is None:
        index = {}
        ledger = library.OPERATING_ACCOUNTS.root / "accounts.sqlite3"
        try:
            if ledger.is_symlink():
                raise ValueError
            with readonly(ledger) as db:
                if has_table(db, "output_grant"):
                    for row in db.execute("SELECT path,owner,digest FROM output_grant"):
                        index[row["path"]] = (json.loads(row["owner"]), row["digest"])
        except (ValueError, OSError, sqlite3.Error):
            raise HTTPException(503, "暂时无法读取文件归属，请核对经营记录") from None
        if state is not None:
            state.library_owners = index
    return index


@contextmanager
def output_grants(library, request, owner, files):
    """Use only for paths reserved by the server; roll back when exclusive creation fails."""
    if not owner:
        yield
        return
    data = json.dumps(owner, sort_keys=True)
    with library.OPERATING_ACCOUNTS.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS output_grant(
            path TEXT PRIMARY KEY, owner TEXT NOT NULL, digest TEXT)""")
        for name, digest in files.items():
            key = _path_key(name)
            db.execute("INSERT OR IGNORE INTO output_grant VALUES(?,?,?)", (key, data, digest))
            stored = db.execute("SELECT owner,digest FROM output_grant WHERE path=?", (key,)).fetchone()
            if tuple(stored) != (data, digest):
                raise HTTPException(409, "该文件已有其他交付记录，原件已保留")
        yield
    if getattr(request, "state", None) is not None:
        request.state.library_owners = None


def _editorial_sources(library, request):
    state = getattr(request, "state", None)
    index = getattr(state, "editorial_files", None)
    if index is not None:
        return index
    index = {}
    try:
        for item in Manuscripts(library.OUTPUTS_DIR).list():
            if item.get("source") != "Skills Flow":
                continue
            meta = item.get("metadata") or {}
            images = meta.get("images", [])
            for i, relative in enumerate(item.get("media", [])):
                if not relative.casefold().startswith(("editorial-charts/", "editorial-images/")):
                    continue
                credit = images[i]
                digest = item["mediaHashes"][i]
                if credit.get("sha256") != digest:
                    continue
                index.setdefault(_path_key(relative), []).append((meta, credit, digest))
    except (OSError, Missing, KeyError, ValueError, AttributeError, IndexError, TypeError):
        raise HTTPException(503, "暂时无法核对采编原件，请检查稿件库") from None
    if state is not None:
        state.editorial_files = index
    return index


def _editorial_owner(library, request, relative, account, author):
    for meta, credit, digest in _editorial_sources(library, request).get(_path_key(relative), []):
        owner = meta.get("accountId")
        generation = meta.get("bindingGeneration")
        if owner is None or (owner and (type(generation) is not int or owner != account)):
            continue
        if owner:
            scope = dict(accountId=owner, bindingGeneration=generation, platform=meta.get("platform"))
            require_owner(library.OPERATING_ACCOUNTS, scope, account)
            if author is not None and any(author.get(k) != v for k,v in scope.items()):
                raise HTTPException(403, _DENIED)
        if relative.casefold().startswith("editorial-images/"):
            with readonly(library.OPERATING_ACCOUNTS.root / "sku-library.sqlite3") as db:
                if not db or not credit.get("assetId"):
                    continue
                asset = sku_library.allow(db, credit["assetId"], "production", account)
                if (asset["digest"], asset["version"]) != (digest, credit.get("assetVersion")):
                    raise HTTPException(409, "素材版本已变化，请重新核对")
        return owner or None, digest
    raise HTTPException(403, "请从原采编账号核对图片及使用权")


def _verified_owner(library, request, relative, path, *, verify_bytes, author=None, ancestry=()):
    record = parent_reference(library.OUTPUTS_DIR, relative, request)
    if record:
        if len(ancestry) >= 64 or relative in ancestry:
            raise HTTPException(409, "无法核对制作来源链")
        parent = record["input"]["path"]
        original = library_file(library.OUTPUTS_DIR, parent, allow_root_media=True, allow_root_document=True)
        _verified_owner(library, request, parent, original, verify_bytes=verify_bytes, author=author,
                        ancestry=(*ancestry, relative))
        if record["owner"]:
            require_owner(library.OPERATING_ACCOUNTS, record["owner"],
                          author["accountId"] if author is not None else _viewer(library, request))
        if verify_bytes:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != record["output"]["sha256"]:
                    raise HTTPException(409, "派生文件已变化，请从原件重新制作")

    key = _path_key(relative)
    project = key.partition("/")[0] + "/"
    owners = _owner_index(library, request)
    owner = require_output_owner(library, request, relative, verify_bytes=verify_bytes, author=author)
    editorial = project in ("editorial-charts/", "editorial-images/")
    if re.fullmatch(r"对话文件-[a-f0-9]{24}/", project) and project not in owners:
        raise HTTPException(403, _MISSING_RECEIPT)
    expected = None
    if key in owners or project in owners or editorial:
        # The tree can contain thousands of files from one account. Cache only
        # during this read projection; editing and exporting revalidate below.
        state = getattr(request, "state", None)
        viewer = None
        if not verify_bytes and author is None and state is not None:
            if not hasattr(state, "library_viewer"):
                state.library_viewer = selected_owner(library, request)
            viewer = state.library_viewer
        if viewer is not None:
            account = viewer.get("accountId")
        else:
            account = author["accountId"] if author is not None else _viewer(library, request)
        for entry in (project, key):
            if entry in owners:
                scope, expected = owners[entry]
                if not isinstance(scope, dict) or not scope.get("accountId"):
                    raise HTTPException(403, "无法核实文件的原始归属，请回到原会话核对")
                if viewer is not None:
                    if viewer != scope:
                        raise HTTPException(403, _DENIED)
                else:
                    require_owner(library.OPERATING_ACCOUNTS, scope, account)
                if author is not None and any(author.get(k) != v for k, v in scope.items()):
                    raise HTTPException(403, _DENIED)
                owner = scope["accountId"]
        if editorial:
            owner, expected = _editorial_owner(library, request, relative, account, author)
        if verify_bytes and expected:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise HTTPException(409, "交付原件已变化，请回到原账号核对版本")
    return _studio_owner(library, request, relative, path, verify_bytes=verify_bytes, author=author) or owner


def _studio_owner(library, request, relative, path, *, verify_bytes, author=None):
    location = relative
    relative = relative.casefold()
    project, _, filename = relative.partition("/")
    if re.fullmatch(r"editorial-[a-f0-9]{32}", project) and filename != "cover.png":
        raise HTTPException(403, _MISSING_RECEIPT)
    rendered = re.fullmatch(r"(?:carousel|vertical)-[a-f0-9]{32}", project)
    if not rendered and not re.fullmatch(r"editorial-[a-f0-9]{32}/cover\.png", relative):
        return
    ledger = library.OPERATING_ACCOUNTS.root / "accounts.sqlite3"
    try:
        if ledger.is_symlink():
            raise ValueError
        with readonly(ledger) as db:
            table = "manuscript_render" if rendered else "manuscript_art"
            if not db or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone():
                raise HTTPException(403, _MISSING_RECEIPT)
            if rendered:
                records = [
                    dict(scope=row["scope"], signature=json.loads(row["files"]).get(filename))
                    for row in db.execute("SELECT scope,files FROM manuscript_render WHERE project=?", (project,))
                ]
            else:
                records = db.execute(
                    "SELECT scope,signature,state FROM manuscript_art WHERE media=?",
                    (relative,),
                ).fetchall()
        if len(records) != 1:
            raise HTTPException(403, _MISSING_RECEIPT)
        row = records[0]
        if not rendered and row["state"] != "succeeded":
            raise HTTPException(403, "出图结果尚未核验，请从工作室查回原请求")
        scope = json.loads(row["scope"])
        if not isinstance(scope, dict) or not isinstance(scope.get("accountId"), str):
            raise HTTPException(403, _MISSING_RECEIPT)
        owner = scope["accountId"] or None
        generation = scope.get("bindingGeneration")
        if owner:
            # A legacy receipt without a generation may only describe the
            # original, never-bound identity. Binding generations never decrease.
            if "bindingGeneration" not in scope:
                generation = 0
            if type(generation) is not int or generation < 0 or scope.get("platform") not in PLATFORMS:
                raise HTTPException(403, _MISSING_RECEIPT)
            if author is not None:
                if (owner, scope["platform"], generation) != (
                    author["accountId"], author["platform"], author["bindingGeneration"]
                ):
                    raise HTTPException(403, "托管素材的账号或绑定不匹配，请重新选图")
            else:
                _require_account(library, request, owner, platform=scope["platform"], generation=generation)
        elif generation is not None or scope.get("contractDigest") or scope.get("packageVersion") is not None:
            raise HTTPException(403, _MISSING_RECEIPT)
        if not verify_bytes:
            return owner
        if not row["signature"]:
            raise HTTPException(403, _MISSING_RECEIPT)
        original = _regular(library.OUTPUTS_DIR, location)
        if original != path.resolve():
            raise HTTPException(403, _DENIED)
        with original.open("rb") as image:
            if hashlib.file_digest(image, "sha256").hexdigest() != row["signature"]:
                raise HTTPException(409, "出图原件已变化，请从工作室查回原请求。")
        return owner
    except (OSError, ValueError, TypeError, AttributeError, sqlite3.Error):
        raise HTTPException(503, "出图归属暂时无法核对。") from None


def require_export_media(
    library, request, media: list[str], *, package_account: str | None = None
):
    """Return the one named scope, keeping shared media usable in mixed packages."""
    named = set()
    for relative in dict.fromkeys(media):
        path = library_file(library.OUTPUTS_DIR, relative, allow_root_media=True)
        owner = require_art_owner(library, request, relative, path)
        if owner:
            named.add(owner)
        if len(named) > 1 or (owner and package_account is not None and owner != package_account):
            raise HTTPException(
                403, "请选择插图所属经营账号导出交接包，或改用共享素材。"
            )
    return next(iter(named), None)



@dataclass(frozen=True)
class OutputLibrary:
    """Use browser selection or the worker's server-pinned account, never a job payload."""

    OUTPUTS_DIR: Path
    OPERATING_ACCOUNTS: AccountDirectory
    request: object | None = None
    owner: dict | None = None

    def __post_init__(self):
        if self.owner is not None and self.request is not None:
            raise ValueError("文件读取只允许一个授权来源")

    def selected(self):
        if self.owner is None:
            return selected_owner(self, self.request)
        require_owner(self.OPERATING_ACCOUNTS, self.owner, self.owner.get("accountId"))
        return dict(self.owner)

    def admit(self, relative):
        path = library_file(self.OUTPUTS_DIR, relative, allow_root_media=True, allow_root_document=True)
        author = self.selected() if self.owner is not None else None
        _verified_owner(self, self.request, relative, path, verify_bytes=True, author=author or None)
        return path

    def refresh(self):
        state = getattr(self.request, "state", None)
        if state is not None:
            for field in ("production_sources", "library_owners", "media_task_owners", "editorial_files"):
                setattr(state, field, None)
