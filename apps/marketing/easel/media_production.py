"""Local, version-pinned derivatives of files admitted by the content library."""

from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, UploadFile, Form
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from .harnesses.store import write_json
from .manuscripts import Manuscripts
from .output_lineage import ACTIONS, describe, folder, parent_reference, protect as protect, records
from .output_library import OutputLibrary, output_grants
from .paper_figure import Explanation, OPERATIONS, produce
from .output_revision import revision
from .recovery import RestoredOutputsUnavailable

LIMIT = 64 * 1024 * 1024
CHANGED = "原件已更新，请重新打开并核对输入版本"


class Production(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    path: str = Field(min_length=1, max_length=1000)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    workspaceScope: str
    operation: Literal["square", "frame", "clip", "audio", "page", "excerpt", "script", "figure_card", "figure_video"]
    explanation: Explanation | None = None
    start: float = Field(default=0, ge=0, le=86400)
    end: float = Field(default=8, gt=0, le=86520)
    page: int = Field(default=1, ge=1, le=100000)


def choices(path):
    suffix = path.suffix.lower()
    if suffix in {".png", ".webp", ".jpg", ".jpeg", ".bmp", ".gif"}:
        return ["square"]
    if suffix in {".mp4", ".mov", ".webm", ".mkv", ".m4v"}:
        return ["frame", "clip", "audio"]
    if suffix in {".mp3", ".wav", ".m4a", ".ogg", ".flac"}:
        return ["audio"]
    if suffix == ".pdf":
        return ["page", "excerpt"]
    if suffix in {".txt", ".markdown", ".md", ".srt", ".vtt", ".csv"}:
        return ["script"]
    return []


def record_edit(library, scope, req, relative, target, raw):
    key = uuid4().hex
    try:
        source = library.OUTPUTS_DIR / req.path
        if source.is_symlink() or sha256(source.read_bytes()).hexdigest() != req.sha256:
            raise HTTPException(409, CHANGED)
        item = describe(
            key,
            scope,
            "edit",
            {},
            req.path,
            req.sha256,
            relative,
            sha256(raw).hexdigest(),
        )
        write_json(folder(library.OUTPUTS_DIR) / (key + ".json"), item)
    except (OSError, HTTPException):
        if (
            target.exists()
            and not target.is_symlink()
            and target.stat().st_nlink == 2
            and sha256(target.read_bytes()).hexdigest() == sha256(raw).hexdigest()
        ):
            target.unlink(missing_ok=True)
        raise


def transform(content, job):
    op = job.operation
    try:
        if op == "script":
            text = content.decode("utf-8-sig").strip()
            if not text or "\0" in text or len(content) > 2 * 1024 * 1024:
                raise HTTPException(422, "请选择 2 MiB 内的非空 UTF-8 文本")
            return (text + "\n").encode(), {}
        if op == "square":
            with Image.open(BytesIO(content)) as image:
                if image.width * image.height > 32_000_000:
                    raise HTTPException(422, "图片超过 3200 万像素，请先缩小")
                side = min(1080, image.width, image.height)
                buffer = BytesIO()
                ImageOps.fit(
                    ImageOps.exif_transpose(image).convert("RGBA"), (side, side)
                ).save(buffer, "PNG")
                return buffer.getvalue(), {"边长": side, "裁切": "居中"}
        if op in ("page", "excerpt"):
            import pymupdf

            with pymupdf.open(stream=content, filetype="pdf") as doc:
                if doc.needs_pass or job.page > len(doc):
                    raise HTTPException(422, "该 PDF 已加密或页码超出范围")
                page = doc[job.page - 1]
                if op == "page":
                    scale = min(2, 2048 / max(page.rect.width, page.rect.height))
                    data = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes(
                        "png"
                    )
                else:
                    data = page.get_text().strip().encode()
                    if not data:
                        raise HTTPException(
                            422, "此页没有可提取文字，可先导出原页并人工核对"
                        )
                return data, {"原页": job.page}
        from .capture_returns import inspect_media
        from .creative_media import video_excerpt

        if op != "frame" and not 0 < job.end - job.start <= 120:
            raise HTTPException(422, "请设置有效的起止秒数，单段最长 120 秒")
        params = {"开始秒": job.start}
        if op != "frame":
            params["结束秒"] = job.end
        if op == "clip":
            clip, _ = video_excerpt(content, [job.start, job.end])
            return clip, params
        command = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "pipe",
            "-format_whitelist",
            "mov,matroska,webm,mp3,ogg,flac,wav",
            "-i",
            "pipe:0",
            "-ss",
            str(job.start),
        ]
        if op == "frame":
            command += [
                "-map",
                "0:v:0",
                "-frames:v",
                "1",
                "-vf",
                "scale=1920:1920:force_original_aspect_ratio=decrease",
                "-c:v",
                "png",
                "-f",
                "image2pipe",
            ]
        else:
            command += [
                "-t",
                str(job.end - job.start),
                "-map",
                "0:a:0",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                "-f",
                "s16le",
            ]
        data = inspect_media(command + ["pipe:1"], content, 45).stdout
        if not data:
            raise ValueError
        if op == "audio":
            import wave

            if abs(len(data) / (44100 * 4) - (job.end - job.start)) > 0.05:
                raise HTTPException(422, "音轨不足所选时长，请缩短片段")
            buf = BytesIO()
            with wave.open(buf, "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", "NONE"))
                out.writeframes(data)
            data = buf.getvalue()
        return data, params
    except (
        ValueError,
        RuntimeError,
        OSError,
        ZeroDivisionError,
        Image.DecompressionBombError,
        subprocess.CalledProcessError,
    ) as error:
        raise HTTPException(
            422, "无法读取所选内容，请核对编码、轨道、页码或时间范围"
        ) from error


class ProductionService:
    """The HTTP route and trusted local workers share admission and commit checks."""

    def __init__(self, store, *, request=None, owner=None):
        self.store = store
        self.library = OutputLibrary(store.outputs, store.accounts, request=request, owner=owner)

    def admit(self, name):
        try:
            self.store.require_outputs()
        except RestoredOutputsUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        return self.library.admit(name)

    def detail(self, path: str):
        root = self.store.outputs
        source = self.admit(path)
        owner = self.library.selected()
        version = revision(source, path)
        if not version:
            raise HTTPException(409, CHANGED)
        history = []
        for item in records(root):
            if item["owner"] and item["owner"] != owner:
                continue
            if path not in (item["input"]["path"], item["output"]["path"]):
                continue
            try:
                for ref in (item["input"], item["output"]):
                    actual = self.admit(ref["path"])
                    with actual.open("rb") as stream:
                        ref["current"] = (
                            file_digest(stream, "sha256").hexdigest() == ref["sha256"]
                        )
            except HTTPException:
                continue
            history.append(item)
        actions = choices(source)
        if any(row["operation"] == "page" and row["output"]["path"] == path
               and row["input"]["current"] and row["output"]["current"] for row in history):
            actions = [*OPERATIONS, *actions]
        return {
            "revision": version,
            "history": history,
            "actions": [
                {"id": key, "label": ACTIONS[key][0]} for key in actions
            ]
            if source.stat().st_size <= LIMIT
            else [],
        }

    def create(self, job: Production):
        store = self.store
        root = store.outputs

        def check():
            scope = self.library.selected()
            expected = (
                f"{scope['accountId']}_{scope['bindingGeneration']}"
                if scope
                else "local"
            )
            if job.workspaceScope != expected:
                raise HTTPException(409, "经营账号或绑定已切换，请在原账号操作")
            path = self.admit(job.path)
            if revision(path, job.path) != job.revision:
                raise HTTPException(409, CHANGED)
            if job.operation in OPERATIONS:
                page = parent_reference(root, job.path, self.library.request)
                if not page or page["operation"] != "page" or page["owner"] != scope:
                    raise HTTPException(422, "请从论文原页制作讲解")
            elif job.operation == "dialogue":
                if not scope or choices(path) != ["audio"] or job.explanation is not None:
                    raise HTTPException(422, "请从经营账号中的录音制作整理包")
            elif job.operation not in choices(path) or job.explanation is not None:
                raise HTTPException(422, "不支持此操作")
            if path.stat().st_size > LIMIT:
                raise HTTPException(422, "不支持当前文件或文件超过 64 MiB")
            return path, scope

        def check_inputs():
            # Historical outputs remain inspectable after a source edit. A new
            # transform must start from the exact recorded input chain.
            relative = job.path
            while record := parent_reference(root, relative, self.library.request):
                source_ref = record["input"]
                relative = source_ref["path"]
                path = self.admit(relative)
                with path.open("rb") as stream:
                    if file_digest(stream, "sha256").hexdigest() != source_ref["sha256"]:
                        raise HTTPException(409, "续作的来源文件已变化，请核对原制作记录")

        source, owner = check()
        key = job.commandId.hex
        signature = sha256(job.model_dump_json(exclude_none=True).encode()).hexdigest()
        receipt = folder(root) / (key + ".json")

        def prior():
            if not receipt.exists():
                return
            if receipt.is_symlink():
                raise HTTPException(409, "制作记录无法核对")
            item = json.loads(receipt.read_text(encoding="utf8"))
            if item.get("signature") != signature or item["owner"] != owner:
                raise HTTPException(409, "操作编号已使用，请核对原制作记录")
            path = self.admit(item["output"]["path"])
            if sha256(path.read_bytes()).hexdigest() != item["output"]["sha256"]:
                raise HTTPException(409, "上次产物已变化，请核对原项目")
            return item

        if result := prior():
            return result
        check_inputs()
        with source.open("rb") as stream:
            content = stream.read(LIMIT + 1)
        if len(content) > LIMIT or revision(source, job.path) != job.revision:
            raise HTTPException(409, CHANGED)
        if job.operation in OPERATIONS:
            page = parent_reference(root, job.path, self.library.request)
            if sha256(content).hexdigest() != page["output"]["sha256"]:
                raise HTTPException(409, CHANGED)
            raw, params = produce(content, job, page)
        elif job.operation == "dialogue":
            from .audio_desk import previous, render

            raw, params = render(self, content, job)
        else:
            raw, params = transform(content, job)
        with Manuscripts(root).media_lock():
            self.library.refresh()
            check()
            if result := prior():
                return result
            check_inputs()
            if job.operation == "dialogue":
                previous(self, job)
            label, ext = ACTIONS[job.operation]
            project = root / ("续作-" + key)
            name = source.stem[:44] + "-" + label + ext
            relative = project.name + "/" + name
            digest = sha256(raw).hexdigest()
            item = describe(
                key,
                owner,
                job.operation,
                params,
                job.path,
                sha256(content).hexdigest(),
                relative,
                digest,
            )
            if job.explanation:
                item["explanation"] = job.explanation.model_dump(mode="json")
            item["signature"] = signature
            item["input"]["revision"] = job.revision
            item["input"]["mediaTasks"] = [
                {
                    "id": task["id"],
                    "provider": task["provider"],
                    "status": task["status"],
                }
                for task in store.inventory(
                    readonly=True, account=owner.get("accountId")
                )["items"]
                if job.path in task["files"]
            ]
            try:
                with tempfile.TemporaryDirectory(
                    prefix=".production-", dir=root
                ) as temp:
                    tmp = Path(temp)
                    (tmp / name).write_bytes(raw)
                    kind = {
                        ".png": "poster",
                        ".mp4": "video",
                        ".wav": "audio",
                        ".zip": "other",
                        ".txt": "article",
                    }[ext]
                    write_json(
                        tmp / ".easel.json",
                        {
                            "title": Path(name).stem,
                            "kind": kind,
                            "status": "draft",
                            "deliverables": [name],
                        },
                    )
                    if os.path.lexists(project):
                        raise HTTPException(409, "输出目录已存在，请核对制作记录")
                    with output_grants(self.library, self.library.request, owner, {relative: digest}):
                        write_json(receipt, item)
                    tmp.rename(project)
            except OSError as exc:
                if not project.exists():
                    receipt.unlink(missing_ok=True)
                raise HTTPException(503, "无法保存派生文件，请检查存储空间") from exc
            return item


def routes(store):
    from . import audio_desk, episode_desk, production_batches, skill_records

    router = APIRouter(prefix="/production")
    router.include_router(audio_desk.routes(store))
    episode_desk.register(router, store, ProductionService)
    skill_records.register(router, store, ProductionService)
    production_batches.register(router, store, ProductionService)

    @router.post("/paper")
    def paper(request: Request, file: UploadFile, workspaceScope: str = Form(...)):
        from .paper_import import import_pdf

        return import_pdf(ProductionService(store, request=request), file, workspaceScope)

    @router.get("")
    def detail(request: Request, path: str):
        return ProductionService(store, request=request).detail(path)

    @router.post("")
    def create(request: Request, job: Production):
        return ProductionService(store, request=request).create(job)

    return router
