"""Frame-quantized local episode rendering. Sources are admitted snapshots."""

from collections import OrderedDict
from threading import Lock
import json
import subprocess
from hashlib import file_digest
from typing import Literal

from fastapi import HTTPException
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field

from .manuscript_video import _font

FPS = 25
WIDTH, HEIGHT = 540, 960
FORMATS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,webm,mp3,ogg,flac,wav",
]


class Source(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )
    path: str = Field(min_length=1, max_length=1000)
    revision: str = Field(pattern="^[0-9a-f]{64}$")


class Shot(Source):
    start: float = Field(ge=0, le=86400)
    end: float = Field(gt=0, le=86520)
    caption: str = Field(min_length=1, max_length=24, pattern=r"^[^\r\n<>]+$")
    action: str = Field(min_length=1, max_length=160)
    position: Literal["top", "bottom"]
    voice: Source | None = None
    sound: Literal["original", "silent", "voice"]

    @property
    def frames(self):
        return round((self.end - self.start) * FPS)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run(*args):
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=150
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(
            422, "本机解码或合成失败，请检查 FFmpeg、片段时长和编码"
        ) from exc


def probe(path):
    info = json.loads(
        run(
            "ffprobe",
            "-v",
            "error",
            *FORMATS,
            "-show_entries",
            "stream=codec_type,width,height,duration,r_frame_rate,nb_frames:format=duration",
            "-of",
            "json",
            path,
        )
    )
    return {s["codec_type"]: s for s in info["streams"]} | {
        "duration": float(info["format"].get("duration", 0))
    }


def stamp(frames):
    seconds, ms = divmod(frames * 40, 1000)
    return f"00:{seconds // 60:02}:{seconds % 60:02},{ms:03}"


def overlay(shot, path):
    image = Image.new("RGBA", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image)
    font = _font(30)
    text = "\n".join(shot.caption[i : i + 12] for i in range(0, len(shot.caption), 12))
    y = 120 if shot.position == "top" else 802
    # Leave the source title, progress bar and baked-in figure labels visible.
    half_height = 50 if "\n" in text else 25
    bounds = [32, y - half_height, WIDTH - 32, y + half_height]
    draw.rounded_rectangle(bounds, 14, fill=(0, 0, 0, 185))
    draw.multiline_text(
        (WIDTH // 2, y),
        text,
        fill="white",
        font=font,
        anchor="mm",
        align="center",
        spacing=8,
    )
    image.save(path)
    return bounds


# A bounded process-local cache of normalized, silent frames. Callers must first
# admit and snapshot every input in the current workspace. No account metadata,
# caption, soundtrack, or public path is stored here.
_PICTURES = OrderedDict()
_CACHE_BYTES = 32 * 1024**2
_CACHE_LOCK = Lock()
_FFMPEG = ("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y")


def normalized_picture(shot, source, source_hash, path):
    key = (source_hash, shot.start, shot.frames, WIDTH, HEIGHT, FPS)
    with _CACHE_LOCK:
        data = _PICTURES.get(key)
        if data is not None:
            _PICTURES.move_to_end(key)
    if data is not None:
        path.write_bytes(data)
        return
    # Keep frames lossless between normalization and captioning.
    run(
        *_FFMPEG,
        *FORMATS,
        "-ss",
        str(shot.start),
        "-i",
        source,
        "-map",
        "0:v:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        f"setpts=PTS-STARTPTS,fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},setsar=1",
        "-frames:v",
        str(shot.frames),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "0",
        "-pix_fmt",
        "yuv420p",
        path,
    )
    if int(probe(path)["video"].get("nb_frames", 0)) != shot.frames:
        raise HTTPException(422, "片段实际帧数不足，请缩短终点后重试")
    if path.stat().st_size <= _CACHE_BYTES:
        data = path.read_bytes()
        with _CACHE_LOCK:
            _PICTURES[key] = data
            while sum(map(len, _PICTURES.values())) > _CACHE_BYTES:
                _PICTURES.popitem(last=False)


def render_shot(shot, sources, output, mask, source_hash, picture=None):
    source = sources[shot.path]
    info = probe(source)
    if (
        "video" not in info
        or shot.end > float(info["video"].get("duration", info["duration"])) + 0.001
    ):
        raise HTTPException(422, "高光范围超出原片，请核对起止秒数")
    if picture:
        args = [*FORMATS, "-i", picture]
        video = ["-map", "0:v:0", "-c:v", "copy"]
    else:
        normalized = mask.with_name("normalized.mp4")
        normalized_picture(shot, source, source_hash, normalized)
        args = [*FORMATS, "-i", normalized, "-i", mask]
        video = [
            "-filter_complex",
            "[0:v][1:v]overlay=0:0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
        ]
    audio = "1:a:0" if picture else "2:a:0"
    if shot.voice:
        voice = sources[shot.voice.path]
        if "audio" not in probe(voice):
            raise HTTPException(422, "配音文件缺少声音轨")
        args += [*FORMATS, "-i", voice]
    elif shot.sound == "silent" or "audio" not in info:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    else:
        args += [*FORMATS, "-ss", str(shot.start), "-i", source]
    duration = str(shot.frames / FPS)
    run(
        *_FFMPEG,
        *args,
        *video,
        "-map",
        audio,
        "-af",
        f"asetpts=PTS-STARTPTS,aresample=48000,apad,atrim=duration={duration}",
        "-t",
        duration,
        "-ac",
        "2",
        "-c:a",
        "aac",
        output,
    )
    if int(probe(output)["video"].get("nb_frames", 0)) != shot.frames:
        raise HTTPException(422, "片段实际帧数不足，请缩短终点后重试")


def assemble(clips, ready, total, picture=None):
    graph, tracks, args = [], [], []
    for i, (path, frames) in enumerate(clips):
        args += [*FORMATS, "-i", path]
        if not picture:
            graph.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}]")
            tracks.append(f"[v{i}]")
        graph.append(f"[{i}:a]atrim=duration={frames / FPS},asetpts=PTS-STARTPTS[a{i}]")
        tracks.append(f"[a{i}]")
    if picture:
        args += [*FORMATS, "-i", picture]
        video = ["-map", f"{len(clips)}:v:0", "-c:v", "copy"]
        suffix = "v=0:a=1[a]"
    else:
        video = ["-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
        suffix = "v=1:a=1[v][a]"
    graph.append("".join(tracks) + f"concat=n={len(clips)}:{suffix}")
    movie = ready / "episode.mp4"
    run(
        *_FFMPEG,
        *args,
        "-filter_complex",
        ";".join(graph),
        *video,
        "-map",
        "[a]",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        movie,
    )
    info = probe(movie)
    stream = info["video"]
    if (
        int(stream.get("nb_frames", 0)) != total
        or stream["r_frame_rate"] != "25/1"
        or abs(info["duration"] - total / FPS) > 0.04
        or "audio" not in info
        or (stream["width"], stream["height"]) != (WIDTH, HEIGHT)
    ):
        raise HTTPException(422, "成片时长、帧率、画幅或声音轨校验失败")
    run(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        movie,
        *([] if picture else ["-map", "0:v", "-frames:v", "1", ready / "cover.jpg"]),
        "-map",
        "0:a",
        "-c:a",
        "copy",
        ready / "sound.m4a",
    )
    return {
        "duration": info["duration"],
        "frames": total,
        "fps": FPS,
        "size": [WIDTH, HEIGHT],
        "externalFee": 0,
    }
