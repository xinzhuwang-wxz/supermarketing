"""Timed dialogue edits. Each delivery is a self-contained, immutable library derivative."""

import base64
from hashlib import sha256
from io import BytesIO
import json
import re
import subprocess
from typing import Literal
import wave
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .capture_returns import inspect_media
from .media_production import Production, ProductionService
from .output_lineage import records
from .output_revision import revision

RATE = 24000
MAX_SECONDS = 360


class Cue(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=4000)
    role: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=1000)
    voice: str = Field(default="", max_length=16000000)


class Dialogue(Production):
    model_config = ConfigDict(str_strip_whitespace=False)
    operation: Literal["dialogue"]
    parent: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    original: str = Field(min_length=1, max_length=200000)
    cues: list[Cue] = Field(min_length=1, max_length=300)
    duck: bool = False
    reviewer: str = Field(default="", max_length=80)


def invalid(reason):
    raise HTTPException(422, reason)


def parse(text):
    cues = []
    for block in re.split(
        r"\n[ \t]*\n+", text.lstrip("\ufeff").strip().replace("\r\n", "\n")
    ):
        lines = block.splitlines()
        if lines and lines[0].isdigit():
            lines.pop(0)
        if len(lines) < 2:
            invalid("请导入 UTF-8 SRT，每条包含起止时间和正文")
        stamps = []
        for stamp in lines[0].split("-->"):
            match = re.fullmatch(
                r"(\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3})", stamp.strip()
            )
            if not match:
                invalid("字幕时码格式应为 00:00:00,000 --> 00:00:01,000")
            h, m, s, ms = map(int, match.groups())
            stamps.append(((h * 60 + m) * 60 + s) * 1000 + ms)
        if (
            len(stamps) != 2
            or stamps[0] >= stamps[1]
            or (cues and stamps[0] < cues[-1]["end"])
        ):
            invalid("字幕时间需正序且不重叠")
        cues.append(
            dict(
                start=stamps[0],
                end=stamps[1],
                text="\n".join(lines[1:]),
                role="原声",
                note="",
                voice="",
            )
        )
    if not 1 <= len(cues) <= 300:
        invalid("请选择 1 至 300 段字幕")
    return cues


def stamp(ms):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes // 60:02}:{minutes % 60:02}:{seconds:02},{ms:03}"


def verify_import(path):
    """Check the actual container and tracks before granting a library file."""
    container = {".m4a": "mov"}.get(path.suffix.lower(), path.suffix.lower()[1:])
    try:
        result = inspect_media(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe",
                "-format_whitelist",
                container,
                "-show_entries",
                "stream=codec_type:stream_disposition=attached_pic",
                "-of",
                "json",
                "pipe:0",
            ],
            path.read_bytes(),
            15,
        )
        streams = json.loads(result.stdout)["streams"]
        if not any(s.get("codec_type") == "audio" for s in streams) or any(
            s.get("codec_type") == "video"
            and not s.get("disposition", {}).get("attached_pic")
            for s in streams
        ):
            raise ValueError
    except (ValueError, KeyError, subprocess.CalledProcessError):
        invalid("录音的内容和文件类型不符，请检查后重试")


def decode(data):
    import numpy as np

    try:
        pcm = inspect_media(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-nostdin",
                "-protocol_whitelist",
                "pipe",
                "-format_whitelist",
                "wav,mp3,flac,ogg,mov,matroska,webm",
                "-i",
                "pipe:0",
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-t",
                str(MAX_SECONDS + 1),
                "-f",
                "s16le",
                "pipe:1",
            ],
            data,
            45,
        ).stdout
    except subprocess.CalledProcessError:
        invalid("无法解码录音，请改用 WAV 或 MP3")
    if not pcm or len(pcm) > MAX_SECONDS * RATE * 2:
        invalid("请使用非空且不超过 6 分钟的录音")
    return np.frombuffer(pcm, dtype="<i2")


def wav(samples):
    buf = BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        out.writeframes(samples.tobytes())
    return buf.getvalue()


def measure(samples):
    import numpy as np

    peak = max(abs(int(samples.min())), abs(int(samples.max())))
    full = np.flatnonzero((samples == -32768) | (samples == 32767))
    return dict(
        ms=round(len(samples) * 1000 / RATE, 3),
        peak=round(float(20 * np.log10(peak / 32768)), 3) if peak else None,
        full=len(full),
        first=round(int(full[0]) * 1000 / RATE, 3) if len(full) else None,
    )


def latest(service, path, version):
    owner = service.library.selected()
    rows = (
        row
        for row in records(service.store.outputs)
        if row["operation"] == "dialogue"
        and row["owner"] == owner
        and row["input"]["path"] == path
        and row["input"]["revision"] == version
    )
    return max(rows, key=lambda row: row["parameters"]["版本"], default=None)


def previous(service, job):
    row = latest(service, job.path, job.revision)
    if (row["id"] if row else "") != job.parent:
        raise HTTPException(409, "已有更新的录音版本，请重新打开原件核对")
    return row


def package(service, row):
    path = service.admit(row["output"]["path"])
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != row["output"]["sha256"]:
        raise HTTPException(409, "录音整理包已变化")
    return ZipFile(BytesIO(raw))


def render(service, content, job):
    import numpy as np

    if sum(len(item.voice) for item in job.cues) > 32000000:
        invalid("请分批保存替换录音")
    job.reviewer = job.reviewer.strip()
    row = previous(service, job)
    old = {}
    voices = {}
    original = parse(job.original)
    if len(original) != len(job.cues):
        invalid("段落数与原字幕不符")
    if row:
        with package(service, row) as prior:
            old = json.loads(prior.read("manifest.json"))
            if job.original != old["original"]:
                invalid("请沿用原字幕并逐段修订")
            source = np.frombuffer(prior.read("source.wav")[44:], dtype="<i2")
            mixed = np.frombuffer(prior.read("mix.wav")[44:], dtype="<i2").copy()
            for cue in old["cues"]:
                key = cue["voice"]
                if key and key not in voices:
                    voices[key] = prior.read("voices/" + key + ".wav")
    else:
        source = decode(content)
        mixed = source.copy()
    cues = []
    tracks = {}
    edits = []
    redo = []
    subtitles = []
    end = 0
    for i, item in enumerate(job.cues):
        n = i + 1
        before = old["cues"][i] if old else original[i]
        start, stop = item.start * 24, item.end * 24
        if start < end or stop <= start or stop > len(source):
            invalid(f"第 {n} 段超出录音、倒序或与上一段重叠")
        if re.search(r"\n\s*\n|\r", item.text):
            invalid(f"第 {n} 段正文含空行")
        end = stop
        cue = item.model_dump()
        key = item.voice
        if key:
            if key.startswith("data:"):
                try:
                    audio = base64.b64decode(key.split(",", 1)[1], validate=True)
                except (ValueError, IndexError):
                    invalid("替换录音编码有误")
                key = sha256(audio).hexdigest()
                if key not in voices:
                    voices[key] = wav(decode(audio))
            elif not key == before["voice"] or key not in voices:
                invalid("无法复用该段录音，请重新选择")
            cue["voice"] = key
            tracks[key] = voices[key]
            samples = np.frombuffer(voices[key][44:], dtype="<i2")
            if len(samples) > stop - start:
                invalid(
                    f"第 {n} 段录音过长（{len(samples) / 24:.1f} 毫秒），请延长字幕或换短录音"
                )
            cue["voiceStats"] = measure(samples)
        fields = [
            k
            for k in ("start", "end", "role", "text", "voice", "note")
            if cue[k] != before[k]
        ]
        if fields:
            edits.append(
                dict(
                    segment=n,
                    before={k: before[k] for k in fields},
                    after={k: cue[k] for k in fields},
                )
            )
        if set(fields) & {"voice", "start", "end"} or (
            key and job.duck != old.get("duck")
        ):
            redo.append(n)
        cues.append(cue)
        subtitles.append(
            f"{n}\n{stamp(item.start)} --> {stamp(item.end)}\n{item.text}\n"
        )
    if job.reviewer and (not old or edits or old["duck"] != job.duck):
        invalid("请先保存修改并回听这一版，再登记复核")
    if old:
        for n in redo:
            prior_cue = old["cues"][n - 1]
            region = slice(prior_cue["start"] * 24, prior_cue["end"] * 24)
            mixed[region] = source[region]
    if redo:
        for n in redo:
            cue = cues[n - 1]
            if not cue["voice"]:
                continue
            samples = np.frombuffer(tracks[cue["voice"]][44:], dtype="<i2")
            segment = mixed[cue["start"] * 24 : cue["end"] * 24]
            segment[:] = np.rint(
                segment.astype(float) * (10 ** (-24 / 20) if job.duck else 0)
            )
            segment[: len(samples)] = np.clip(
                segment[: len(samples)].astype("i4") + samples, -32768, 32767
            )
    audio = wav(mixed)
    manifest = dict(
        id=job.commandId.hex,
        parent=job.parent,
        version=old.get("version", 0) + 1,
        original=job.original,
        cues=cues,
        edits=edits,
        redo=redo,
        duck=job.duck,
        reviewer=job.reviewer,
        source=measure(source),
        mix=measure(mixed),
        rate=RATE,
        sourceSha256=sha256(content).hexdigest(),
        mixSha256=sha256(audio).hexdigest(),
        path=job.path,
        workspaceScope=job.workspaceScope,
    )
    buf = BytesIO()
    with ZipFile(buf, "w") as out:
        out.writestr(
            "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
        )
        out.writestr("original.srt", job.original)
        out.writestr("revised.srt", "\n".join(subtitles))
        out.writestr("source.wav", wav(source))
        out.writestr("mix.wav", audio)
        for key, data in tracks.items():
            out.writestr("voices/" + key + ".wav", data)
    return buf.getvalue(), {
        "版本": manifest["version"],
        "修改段": ",".join(str(x["segment"]) for x in edits) or "无",
        "重混段": ",".join(map(str, redo)) or "无",
        "复核": job.reviewer or "待复核",
    }


def routes(store):
    router = APIRouter(prefix="/dialogue")

    @router.post("/parse")
    def subtitles(body: dict[str, str]):
        text = body.get("original", "")
        if len(text) > 200000:
            invalid("请缩短字幕")
        return parse(text)

    @router.post("")
    def save(request: Request, job: Dialogue):
        return ProductionService(store, request=request).create(job)

    @router.get("")
    def detail(
        request: Request,
        path: str,
        version: str,
        part: Literal["state", "mix", "srt"] = "state",
        key: str = "",
    ):
        service = ProductionService(store, request=request)
        if revision(service.admit(path), path) != version:
            raise HTTPException(409, "原件已更新")
        row = latest(service, path, version)
        if not row and part == "state":
            return None
        if not row or (part != "state" and row["id"] != key):
            raise HTTPException(409, "请重新打开当前版本")
        with package(service, row) as archive:
            if part == "state":
                return {
                    **json.loads(archive.read("manifest.json")),
                    "output": row["output"]["path"],
                }
            headers = {"Cache-Control": "no-store"}
            if part == "srt":
                return Response(
                    archive.read("revised.srt"),
                    media_type="application/octet-stream",
                    headers=headers,
                )
            data = archive.read("mix.wav")
            headers["Accept-Ranges"] = "bytes"
            # Browser audio controls seek only when the server honors byte ranges.
            span = re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("range", ""))
            if span:
                first = int(span[1])
                last = min(len(data) - 1, int(span[2]) if span[2] else len(data) - 1)
                if first > last:
                    return Response(
                        status_code=416,
                        headers={"Content-Range": f"bytes */{len(data)}"},
                    )
                headers["Content-Range"] = f"bytes {first}-{last}/{len(data)}"
                return Response(
                    data[first : last + 1],
                    status_code=206,
                    media_type="audio/wav",
                    headers=headers,
                )
            return Response(data, media_type="audio/wav", headers=headers)

    return router
