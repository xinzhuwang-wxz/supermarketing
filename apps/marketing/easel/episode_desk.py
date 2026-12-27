"""Account-scoped episode jobs. A process lock and a durable journal cover retries."""

import os
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .episode_render import FPS, Shot, assemble, digest, overlay, render_shot, stamp
from .file_lock import FileLock
from .harnesses.store import read_json, write_json
from .manuscripts import Manuscripts
from .output_library import output_grants
from .output_lineage import folder, parent_reference
from .output_revision import revision


class Episode(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    workspaceScope: str
    commandId: UUID
    parent: UUID | None = None
    series: str = Field(min_length=1, max_length=60)
    cast: str = Field(min_length=1, max_length=600)
    number: int = Field(ge=1, le=9999)
    shots: list[Shot] = Field(min_length=1, max_length=12)


def directory(root):
    path = folder(root) / "episodes"
    if path.is_symlink():
        raise HTTPException(503, "分集记录不可用")
    return path


def journals(root):
    for path in directory(root).glob("*.json"):
        if path.is_symlink():
            raise HTTPException(503, "请恢复分集记录")
        yield read_json(path)


def resolve(service, job):
    owner = service.library.selected()
    if (
        not owner
        or job.workspaceScope != f"{owner['accountId']}_{owner['bindingGeneration']}"
    ):
        raise HTTPException(409, "请先切回原经营账号并刷新")
    sources = {}
    for shot in job.shots:
        if (
            shot.frames < 5
            or shot.frames > 3000
            or bool(shot.voice) != (shot.sound == "voice")
        ):
            raise HTTPException(422, "每镜须为 0.2–120 秒，独立配音须选定声音文件")
        for source in [shot, shot.voice]:
            if not source:
                continue
            path = service.admit(source.path)
            if path.suffix.lower() not in (
                {".wav", ".mp3", ".m4a", ".ogg", ".flac"}
                if source is shot.voice
                else {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
            ):
                raise HTTPException(422, "请选择视频或对应的声音文件")
            if (
                path.stat().st_size > 64 * 1024**2
                or revision(path, source.path) != source.revision
            ):
                raise HTTPException(409, "素材已变化或超过 64 MiB，请重新核对")
            parent = source.path
            while item := parent_reference(
                service.store.outputs, parent, service.library.request
            ):
                parent = item["input"]["path"]
                if digest(service.admit(parent)) != item["input"]["sha256"]:
                    raise HTTPException(409, "镜头来源已改变")
            sources[source.path] = path
    if (
        sum(s.frames for s in job.shots) > FPS * 240
        or sum(p.stat().st_size for p in sources.values()) > 256 * 1024**2
    ):
        raise HTTPException(422, "每集最长 4 分钟，所选素材合计最多 256 MiB")
    return owner, sources


def version_for(job, history):
    parent = next((r for r in history if r["id"] == str(job.parent)), None)
    if job.parent and (not parent or parent["job"]["series"] != job.series):
        raise HTTPException(409, "请重新选择原剧集")
    matches = [r for r in history if r["job"]["series"] == job.series]
    if matches and not parent:
        raise HTTPException(409, "已有同名系列，请从历史版本续作")
    previous = [r for r in matches if r["job"]["number"] == job.number]
    if previous and max(previous, key=lambda r: r["version"]) != parent:
        raise HTTPException(409, "该集已有更新版本，请从最新版修订")
    if parent and parent["job"]["cast"] != job.cast:
        raise HTTPException(409, "请保留原系列的角色设定")
    return len(previous) + 1, parent


def snapshot_parent(service, parent, name, temp):
    source = service.admit(parent["project"] + "/" + name)
    snapshot = temp / ("parent-" + name)
    shutil.copyfile(source, snapshot)
    if digest(snapshot) != parent["files"][name]:
        raise HTTPException(409, "原版成品已变化，请重新打开核对")
    return snapshot


def render(record, parent, ready, temp, sources, service, receipt):
    job = Episode.model_validate(record["job"])
    clips, cues, timeline = [], [], []
    cursor = 0
    same_picture = bool(parent and len(parent["timeline"]) == len(job.shots))
    for index, shot in enumerate(job.shots, 1):
        name = f"shot-{index}.mp4"
        output = ready / name
        mask = temp / "caption.png"
        bounds = overlay(shot, mask)
        reused = None
        cached = receipt.with_suffix(f".{index}.mp4")
        if (
            not cached.is_symlink()
            and cached.is_file()
            and digest(cached) == record["completed"].get(name)
        ):
            shutil.copyfile(cached, output)
            reused = record["id"]
        picture = None
        if parent:
            current = shot.model_dump(mode="json")
            previous = list(zip(parent["job"]["shots"], parent["timeline"]))
            unchanged = index <= len(previous) and (
                previous[index - 1][1].get("bounds") == bounds
                and all(
                    previous[index - 1][0].get(k) == value
                    for k, value in current.items()
                    if k not in ("voice", "sound")
                )
            )
            same_picture = same_picture and unchanged
            if not reused:
                for old, track in previous:
                    if old == current and track.get("bounds") == bounds:
                        stored = snapshot_parent(service, parent, track["file"], temp)
                        shutil.copyfile(stored, output)
                        reused = parent["id"]
                        break
                if not reused and unchanged:
                    picture = snapshot_parent(
                        service, parent, previous[index - 1][1]["file"], temp
                    )
        if not reused:
            render_shot(
                shot, sources, output, mask, record["inputs"][shot.path], picture
            )
        if reused != record["id"]:
            stage = temp / "saved.mp4"
            shutil.copyfile(output, stage)
            stage.replace(cached)
            record["completed"][name] = digest(output)
            write_json(receipt, record)
        end = cursor + shot.frames
        clips.append((output, shot.frames))
        cues.append(f"{index}\n{stamp(cursor)} --> {stamp(end)}\n{shot.caption}\n")
        timeline.append(
            {
                "start": cursor / FPS,
                "end": end / FPS,
                "bounds": bounds,
                "file": name,
                "sha256": digest(output),
                "reused": reused,
                "pictureReused": parent["id"] if picture else None,
            }
        )
        cursor = end
    movie = None
    if same_picture:
        movie = snapshot_parent(service, parent, "episode.mp4", temp)
        shutil.copyfile(
            snapshot_parent(service, parent, "cover.jpg", temp), ready / "cover.jpg"
        )
    record["spec"] = assemble(clips, ready, cursor, movie)
    record["spec"]["pictureReused"] = parent["id"] if movie else None
    record["timeline"] = timeline
    (ready / "captions.srt").write_text("\n".join(cues), encoding="utf8")
    write_json(
        ready / "storyboard.json",
        {k: record[k] for k in ("id", "job", "version", "spec", "timeline", "inputs")},
    )
    record["files"] = {p.name: digest(p) for p in ready.iterdir()}
    write_json(
        ready / ".easel.json",
        {
            "title": f"{job.series} · 第 {job.number} 集 v{record['version']}",
            "kind": "video",
            "status": "draft",
            "deliverables": ["episode.mp4"],
        },
    )


def finished(root, row):
    if row["state"] == "committing":
        project = root / row["project"]
        if (
            project.is_dir()
            and not project.is_symlink()
            and all(
                (project / f).is_file()
                and not (project / f).is_symlink()
                and digest(project / f) == h
                for f, h in row["files"].items()
            )
        ):
            row["state"] = "ready"
    return row["state"] == "ready"


def produce(service, job):
    root = service.store.outputs
    owner, paths = resolve(service, job)
    receipt = directory(root) / (job.commandId.hex + ".json")
    if receipt.is_symlink():
        raise HTTPException(409, "操作记录不可用")
    record = read_json(receipt)
    payload = job.model_dump(mode="json")
    if record:
        if record["job"] != payload or record["owner"] != owner:
            raise HTTPException(409, "操作编号已使用")
        if finished(root, record):
            service.admit(record["project"] + "/episode.mp4")
            return record
    history = [r for r in journals(root) if r["owner"] == owner and finished(root, r)]
    version, parent = version_for(job, history)
    project = root / ("分集-" + job.commandId.hex)
    if os.path.lexists(project):
        raise HTTPException(409, "目录已存在，请核对原任务")
    record = {
        "job": payload,
        "id": str(job.commandId),
        "owner": owner,
        "version": version,
        "project": project.name,
        "created": record.get("created", time.time()),
        "completed": record.get("completed", {}),
        "state": "running",
        "inputs": {name: digest(p) for name, p in paths.items()},
    }
    write_json(receipt, record)
    try:
        with TemporaryDirectory(dir=root, prefix=".episode-") as tmp:
            temp = Path(tmp)
            ready = temp / "result"
            ready.mkdir()
            copies = {}
            for i, (name, path) in enumerate(paths.items()):
                copy = temp / (str(i) + path.suffix)
                shutil.copyfile(path, copy)
                if digest(copy) != record["inputs"][name]:
                    raise HTTPException(409, "原件已变更")
                copies[name] = copy
            render(record, parent, ready, temp, copies, service, receipt)
            with Manuscripts(root).media_lock():
                service.library.refresh()
                if resolve(service, job)[0] != owner or os.path.lexists(project):
                    raise HTTPException(409, "账号或输出目录已变化")
                grants = {
                    project.name + "/" + name: value
                    for name, value in record["files"].items()
                }
                with output_grants(
                    service.library, service.library.request, owner, grants
                ):
                    record["state"] = "committing"
                    write_json(receipt, record)
                ready.rename(project)
                for index in range(1, len(job.shots) + 1):
                    receipt.with_suffix(f".{index}.mp4").unlink(missing_ok=True)
                record["state"] = "ready"
                write_json(receipt, record)
        return record
    except Exception as exc:
        if not project.exists():
            record["state"] = "interrupted"
            write_json(receipt, record)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(
            503, "合成中断，请检查本机字体、编码器和存储空间并查回原任务"
        ) from exc


def register(router, store, service_type):
    @router.get("/episodes")
    def history(request: Request, workspaceScope: str = ""):
        service = service_type(store, request=request)
        owner = service.library.selected()
        if not owner:
            raise HTTPException(403, "请先选择经营账号")
        if (
            workspaceScope
            and workspaceScope != f"{owner['accountId']}_{owner['bindingGeneration']}"
        ):
            raise HTTPException(409, "账号已切换，请重新打开")
        items = []
        for row in journals(store.outputs):
            if row["owner"] != owner:
                continue
            if not finished(store.outputs, row) and row["state"] != "interrupted":
                probe = FileLock(
                    directory(store.outputs) / (UUID(row["id"]).hex + ".lock")
                )
                if probe.acquire(blocking=False):
                    probe.close()
                    row["state"] = "interrupted"
            items.append(row)
        return sorted(items, key=lambda r: r["created"], reverse=True)

    @router.post("/episodes")
    def create(request: Request, job: Episode):
        path = directory(store.outputs)
        worker = FileLock(path / "render.lock")
        if not worker.acquire(blocking=False):
            raise HTTPException(409, "本机正在合成，请刷新原任务")
        try:
            with FileLock(path / (job.commandId.hex + ".lock")):
                return produce(service_type(store, request=request), job)
        finally:
            worker.close()
