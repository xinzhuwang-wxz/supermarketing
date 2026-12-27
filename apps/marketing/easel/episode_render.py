"""Frame-quantized local episode rendering. Sources are admitted snapshots."""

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


def render_shot(shot, sources, output, mask):
    source = sources[shot.path]
    info = probe(source)
    if (
        "video" not in info
        or shot.end > float(info["video"].get("duration", info["duration"])) + 0.001
    ):
        raise HTTPException(422, "高光范围超出原片，请核对起止秒数")
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-y",
        *FORMATS,
        "-ss",
        str(shot.start),
        "-i",
        source,
        "-i",
        mask,
    ]
    if shot.voice:
        voice = sources[shot.voice.path]
        if "audio" not in probe(voice):
            raise HTTPException(422, "配音文件缺少声音轨")
        args += [*FORMATS, "-i", voice]
        audio = "2:a:0"
    elif shot.sound == "silent" or "audio" not in info:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio = "2:a:0"
    else:
        audio = "0:a:0"
    duration = shot.frames / FPS
    graph = (
        f"[0:v:0]setpts=PTS-STARTPTS,fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},setsar=1,trim=end_frame={shot.frames}[picture];"
        "[picture][1:v]overlay=0:0[v];"
        f"[{audio}]asetpts=PTS-STARTPTS,aresample=48000,apad,atrim=duration={duration}[a]"
    )
    run(
        *args,
        "-filter_complex",
        graph,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-crf",
        "19",
        "-ac",
        "2",
        "-c:a",
        "aac",
        output,
    )
    if int(probe(output)["video"].get("nb_frames", 0)) != shot.frames:
        raise HTTPException(422, "片段实际帧数不足，请缩短终点后重试")


def assemble(clips, ready, total):
    graph, tracks, args = [], [], []
    for i, (path, frames) in enumerate(clips):
        args += [*FORMATS, "-i", path]
        graph += [
            f"[{i}:v]setpts=PTS-STARTPTS[v{i}]",
            f"[{i}:a]atrim=duration={frames / FPS},asetpts=PTS-STARTPTS[a{i}]",
        ]
        tracks.append(f"[v{i}][a{i}]")
    graph.append("".join(tracks) + f"concat=n={len(clips)}:v=1:a=1[v][a]")
    movie = ready / "episode.mp4"
    run(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        *args,
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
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
        "-map",
        "0:v",
        "-frames:v",
        "1",
        ready / "cover.jpg",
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
