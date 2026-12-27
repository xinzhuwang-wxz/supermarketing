"""Short-lived, explicitly opened single-draft handoffs on a trusted local network."""

from __future__ import annotations

import hashlib
import html
import ipaddress
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import segno
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from easel.manual_publish import PLATFORMS, resolve_media
from easel.manuscripts import variant_by_id
from easel.operating_accounts_api import token_digest
from web.output_access import require_export_media, selected_owner, variant_generation
from web.source_accounts import require_publish_allowed
from web.manuscript_extensions import require_source
from web.manuscripts import ManuscriptAPI

TTL = 600
BLOCK = 512 * 1024
VIDEO = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}
NETWORKS = tuple(
    map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
)


class OpenPhone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    confirmed: StrictBool
    operationId: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


def _lan_address():
    # Resolve the outbound interface without transmitting a packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 9))
        address = sock.getsockname()[0]
    if not any(ipaddress.ip_address(address) in network for network in NETWORKS):
        raise HTTPException(
            409, "未找到可以交接的局域网地址，请连接可信 Wi-Fi 或下载交接包"
        )
    return address


def _page(variant, files, account_name=""):
    label, url = PLATFORMS[variant["platform"]]
    target = f"目标账号为 {account_name}，请在创作后台核对当前登录账号。" if account_name else "请核对创作后台当前登录账号。"
    if variant.get("manualOnly") and account_name:
        target = f"创作账号为 {account_name}，未指定发布目标。请在创作后台核对登录账号。"
    record = (
        "发布后可回工作室标记已人工发布。"
        if variant.get("manualOnly") or (variant.get("publishTargetChosen") and not variant["accountId"])
        else "发布成功后回工作室填入作品链接。"
    )
    fields = []
    parts = [(key, name, variant[key]) for key, name in (("title", "标题"), ("body", "正文"), ("tags", "话题"))]
    if variant["platform"] == "twitter-x":
        body = variant["body"]
        tags = [tag.strip().lstrip("#") for tag in re.split("[,，]", variant["tags"])]
        extra = ["#" + tag for tag in dict.fromkeys(tags) if tag and "#" + tag not in body]
        if extra:
            body += "\n\n" + " ".join(extra)
        parts = [("body", "整条帖子", "\n".join(filter(None, [variant["title"], body])))]
    for key, name, value in parts:
        if value:
            fields.append(
                f'<section><label for="{key}">{name}</label><button data-copy="{key}">复制{name}</button>'
                f'<textarea id="{key}" readonly>{html.escape(value)}</textarea></section>'
            )
    media = []
    for i, file in enumerate(files):
        if file.suffix.lower() in VIDEO:
            media.append(
                f'<section class="movie"><video controls playsinline preload="metadata" src="video/{i}"></video>'
                f'<a download="clip{file.suffix.lower()}" href="download/{i}">保存成片</a>'
                '<small>若浏览器无法播放，请先保存原片，再用手机播放器打开。</small></section>'
            )
        else:
            media.append(
                f'<a download="{i + 1:02d}{file.suffix.lower()}" href="image/{i}">'
                f'<img loading="lazy" alt="图片 {i + 1}" src="image/{i}">保存第 {i + 1} 张</a>'
            )
    instructions = "请在链接到期前保存素材，再到官方平台提交。" if media else "请复制文案，到官方平台提交。"
    return f"""<!DOCTYPE html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{label} · 人工发布</title>
<style>body{{max-width:630px;margin:22px auto;padding:0 18px 70px;color:#182536;background:#f6f7fa;font:16px/1.6 system-ui}}
h1{{font-size:22px}}section{{padding:14px;background:white;border-radius:12px;margin:12px 0}}label{{font-weight:bold}}
textarea{{margin-top:12px;width:100%;height:3.5em;font:inherit;border:none;resize:vertical;box-sizing:border-box}}
#body{{height:12em}}button,a{{border:0;background:#e2eaff;border-radius:8px;padding:7px 11px;color:#183f90;text-decoration:none}}
button{{float:right}}main{{display:grid;grid-template-columns:1fr 1fr;gap:10px}}img{{display:block;width:100%;margin-bottom:8px}}
.movie{{grid-column:1/-1;margin:0;display:grid;gap:12px;min-width:0}}video{{width:100%;max-height:65vh;background:black}}
.movie a{{text-align:center;padding:12px}}footer a{{display:block;text-align:center;background:#154bc4;color:white;margin-top:18px}}small{{color:#546174}}</style>
<h1>{label} · 已审核稿件</h1><small>{html.escape(target)}{instructions}{record}</small>
<div role="status"></div>{"".join(fields)}<main>{"".join(media)}</main>
<footer><a href="{url}" target="_blank" rel="noreferrer">打开{label}创作后台 ↗</a></footer>
<script>for (const b of document.querySelectorAll('button')) b.onclick=async()=>{{
const t=document.getElementById(b.dataset.copy); t.focus(); t.select(); t.setSelectionRange(0,t.value.length);
let ok=false;try{{if(navigator.clipboard){{await navigator.clipboard.writeText(t.value);ok=true}}
else ok=document.execCommand('copy')}}catch{{}}b.textContent=ok?'已复制':'请长按复制'}};</script></html>""".encode()


def _snapshot(api, key, vid, revision, request=None):
    with api._store() as store:
        item = store.get(key)
        store.require_latest(item)
        api._require_owner(item, request)
        require_source(item)
        variant = variant_by_id(item, vid, revision)
        api._guard_variant(item, variant, request)
        if (
            variant["status"] not in {"reviewed", "scheduled", "handed_off"}
            or variant["requestOnly"]
        ):
            raise HTTPException(409, "请先审核当前版本")
        from web.manuscript_generation import check
        check(api, item, deepcopy(variant), request, enforce=True)
        account = api._action_account(variant)
        require_publish_allowed(api.web.OPERATING_ACCOUNTS, account)
        if account:
            api._editorial_account(variant["platform"], account, variant_generation(variant) or 0, request)
        require_export_media(api.web, request, variant["media"], package_account=account or None)
        try:
            files = resolve_media(api.web.OUTPUTS_DIR.resolve(), variant["media"])
        except ValueError as error:
            raise HTTPException(409, "素材已不可用，请重新审核") from error
        if variant["format"] == "video" and (len(files) != 1 or files[0].suffix.lower() not in VIDEO):
            raise HTTPException(422, "请先审核一条成片")
        if any(path.suffix.lower() not in IMAGES | VIDEO.keys() for path in files):
            raise HTTPException(422, "手机交接不支持此格式，请使用交接包")
        if any(path.suffix.lower() in IMAGES and path.stat().st_size > 20 * 1024 * 1024 for path in files):
            raise HTTPException(422, "手机交接单图限 20 MB，请先压缩后重新审核")
        if len(files) != len(variant["mediaHashes"]):
            raise HTTPException(409, "审核附件记录不完整")
        return variant, [_freeze(path, expected) for path, expected in zip(files, variant["mediaHashes"])]


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class _Media:
    path: Path
    identity: tuple
    blocks: tuple[bytes, ...]

    def verify(self):
        if self.path.resolve() != self.path or _identity(self.path.stat()) != self.identity:
            raise ValueError

    def stream(self, first, last):
        self.verify()
        with self.path.open("rb") as stream:
            if _identity(os.fstat(stream.fileno())) != self.identity:
                raise ValueError
            index = first // BLOCK
            stream.seek(index * BLOCK)
            while first <= last:
                data = stream.read(BLOCK)
                if not data or hashlib.sha256(data).digest() != self.blocks[index]:
                    raise ValueError
                self.verify()
                yield data[first % BLOCK : last - index * BLOCK + 1]
                index += 1
                first = index * BLOCK


def _freeze(path, expected):
    # One full verification at admission. A seek verifies only the blocks it sends.
    blocks = []
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        identity = _identity(os.fstat(stream.fileno()))
        remaining = identity[2]
        if remaining > 2 * 1024**3:
            raise HTTPException(422, "交接素材超过 2 GB")
        while remaining:
            data = stream.read(min(BLOCK, remaining))
            if not data:
                raise HTTPException(409, "素材已变化，请重新审核")
            remaining -= len(data)
            checksum.update(data)
            blocks.append(hashlib.sha256(data).digest())
    if not blocks or checksum.hexdigest() != expected or _identity(path.stat()) != identity:
        raise HTTPException(409, "素材已变化，请重新审核")
    return _Media(path, identity, tuple(blocks))


def _interval(header, size):
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", header.strip())
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    first = int(start) if start else max(0, size - int(end))
    last = min(size - 1, int(end)) if start and end else size - 1
    if first > last:
        raise ValueError
    return first, last


class _PhoneServer(ThreadingHTTPServer):
    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(10)
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class PhoneLink:
    def __init__(self, api, key, vid, revision, request):
        self.api, self.key, self.vid, self.revision = api, key, vid, revision
        self.code = secrets.token_urlsafe(24)
        self.stopped = threading.Event()
        self.reader = selected_owner(api.web, request)
        self.variant, self.files = _snapshot(api, key, vid, revision, request)
        self.session = token_digest(request)
        account = self.variant["accountId"]
        name = api.web.OPERATING_ACCOUNTS.get(account)["displayName"] if account else ""
        self.page = _page(self.variant, [file.path for file in self.files], name)
        self.expiry = time.monotonic() + TTL
        try:
            self.authorize()
        except (LookupError, ValueError) as error:
            raise HTTPException(409, "稿件、附件或授权已变化，请重新核对") from error
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                try:
                    media, mime, attachment = owner.resource(self.path)
                    size = media.identity[2] if media else len(owner.page)
                    ranges = self.headers.get_all("Range", []) if media else []
                    try:
                        first, last = _interval(",".join(ranges) if ranges else None, size)
                    except ValueError:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.send_header("Cache-Control", "private, no-store")
                        self.end_headers()
                        return
                    chunks = media.stream(first, last) if media else iter([owner.page])
                    initial = next(chunks) if self.command != "HEAD" else None
                except (HTTPException, ValueError, OSError, LookupError):
                    self.send_error(410, "Unavailable")
                    return
                self.send_response(206 if ranges else 200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(last - first + 1))
                if media:
                    self.send_header("Accept-Ranges", "bytes")
                if ranges:
                    self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                if attachment:
                    self.send_header("Content-Disposition", f'attachment; filename="clip{media.path.suffix.lower()}"')
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
                )
                self.end_headers()
                if initial is None:
                    return
                try:
                    checked = time.monotonic()
                    owner.ensure_live()
                    self.wfile.write(initial)
                    for chunk in chunks:
                        if time.monotonic() - checked >= 1:
                            owner.authorize()
                            checked = time.monotonic()
                        owner.ensure_live()
                        self.wfile.write(chunk)
                except (HTTPException, ValueError, OSError, LookupError):
                    # Headers already sent. Truncate rather than append an error page to the movie.
                    self.close_connection = True

        self.server = _PhoneServer((_lan_address(), 0), Handler)
        address, port = self.server.server_address
        self.url = f"http://{address}:{port}/{self.code}/"
        self.thread = threading.Thread(
            target=self.server.serve_forever, args=(0.1,), daemon=True
        )
        self.thread.start()

    def ensure_live(self):
        if self.stopped.is_set() or time.monotonic() >= self.expiry:
            raise ValueError

    def authorize(self):
        self.ensure_live()
        with self.api._store() as store:
            item = store.get(self.key)
            store.require_latest(item)
            require_source(item)
            current = variant_by_id(item, self.vid, self.revision)
            if current != self.variant:
                raise ValueError
            if self.reader:
                self.api._require_session(self.reader["accountId"], self.session)
                self.api._editorial_account(
                    self.reader["platform"], self.reader["accountId"], self.reader["bindingGeneration"], None
                )
            self.api._guard_variant(item, current, None)
            require_publish_allowed(self.api.web.OPERATING_ACCOUNTS, self.api._action_account(current))
            for media in self.files:
                media.verify()

    def resource(self, path):
        prefix = f"/{self.code}/"
        if not path.startswith(prefix):
            raise ValueError
        self.authorize()
        suffix = path[len(prefix):]
        if not suffix:
            return None, "text/html; charset=utf-8", False
        for i, media in enumerate(self.files):
            ext = media.path.suffix.lower()
            if ext in VIDEO:
                if suffix in (f"video/{i}", f"download/{i}"):
                    return media, VIDEO[ext], suffix.startswith("download/")
            elif suffix == f"image/{i}":
                return media, mimetypes.guess_type(media.path.name)[0] or "application/octet-stream", False
        raise ValueError

    def close(self):
        self.stopped.set()
        self.server.shutdown()
        self.server.server_close()


def routes(web):
    lock = threading.Lock()
    links = {}
    preparing = set()
    closed = {}

    def prune():
        now = time.monotonic()
        for key in [key for key, expiry in closed.items() if expiry <= now and key not in preparing]:
            del closed[key]

    def revoke(identifier: str):
        with lock:
            prune()
            # A keepalive DELETE can win the race with the original POST.
            if re.fullmatch(r"[a-f0-9]{32}", identifier):
                closed[identifier] = time.monotonic() + TTL
            pair = links.pop(identifier, None)
        if pair:
            link, timer = pair
            timer.cancel()
            link.close()
        return {"closed": True}

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            for identifier in set(links) | preparing:
                revoke(identifier)

    router = APIRouter(prefix="/api/manuscripts", lifespan=lifespan)

    @router.post("/{key}/variants/{vid}/phone")
    def create(key: str, vid: str, req: OpenPhone, request: Request):
        if not req.confirmed:
            raise HTTPException(422, "请先确认在可信局域网交接")
        identifier = req.operationId or secrets.token_hex(16)
        with lock:
            prune()
            if identifier in closed:
                raise HTTPException(409, "本次手机交接已关闭，请重新确认")
            if identifier in links or identifier in preparing:
                raise HTTPException(409, "本次手机交接已开启，请按原编号关闭")
            if len(links) + len(preparing) >= 5:
                raise HTTPException(409, "请先关闭其他手机交接链接")
            preparing.add(identifier)
        # A large verification must not block closing another link, including its expiry timer.
        link = None
        registered = False
        try:
            link = PhoneLink(ManuscriptAPI(web), key, vid, req.revision, request)
            qr = segno.make(link.url, error="m").png_data_uri(scale=6)
            with lock:
                if identifier in closed:
                    raise HTTPException(409, "本次手机交接已关闭，请重新确认")
                timer = threading.Timer(TTL, revoke, args=[identifier])
                timer.daemon = True
                timer.start()
                links[identifier] = (link, timer)
                registered = True
            return {"id": identifier, "url": link.url, "qr": qr, "seconds": TTL}
        except OSError as error:
            raise HTTPException(503, "无法启动局域网交接，请使用本机下载") from error
        finally:
            with lock:
                preparing.discard(identifier)
            if link and not registered:
                link.close()

    router.delete("/phone/{identifier}")(revoke)
    return router
