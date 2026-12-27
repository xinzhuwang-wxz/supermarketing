#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Render local storyboard assets into a new, reviewable MP4."""

import argparse
from contextlib import nullcontext
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from artifact_checkpoints import ArtifactCheckpoints, atomic_output, fingerprint
from output_paths import OUTPUTS_DIR, source_path, validate_output_path

MODES = ("trim", "auto", "stretch", "loop", "freeze")
# Restrict inputs to ordinary local media. Do not follow remote streams or playlists.
LOCAL = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpeg,mpegts,mp3,wav,aac,"
    "flac,ogg,aiff,image2,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe,gif,ppm_pipe",
]
FFMPEG = "ffmpeg"


def run(*args, cwd=None):
    proc = subprocess.run(args, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL)
    if proc.returncode:
        raise ValueError(
            proc.stderr.decode(errors="replace")[-1600:] or f"{args[0]} 运行失败"
        )
    return proc.stdout


def encode(*args, cwd=None):
    run(FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args, cwd=cwd)


def probe(path, kind):
    info = json.loads(
        run(
            "ffprobe",
            "-v",
            "error",
            *LOCAL,
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            path,
        )
    )
    tracks = {s["codec_type"]: s for s in info["streams"]}
    if kind not in tracks:
        raise ValueError(f"{path} 缺少 {kind} 轨道")
    return tracks[kind].get(
        "duration", info["format"].get("duration")
    ), "audio" in tracks


def number(value, name, minimum=0):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} 须为不小于 {minimum} 的有限数值")
    return value


def load_assets(board, base):
    shots = board.get("shots")
    if not isinstance(shots, list) or not shots:
        raise ValueError("请填写 shots 分镜列表")
    missing = []

    def asset(value, label):
        if (
            not isinstance(value, str)
            or not value
            or not source_path(value, base=base).is_file()
        ):
            missing.append(label)
            return None
        return source_path(value, base=base).resolve()

    for i, shot in enumerate(shots, 1):
        if not isinstance(shot, dict) or bool(shot.get("image")) == bool(
            shot.get("video")
        ):
            missing.append(f"镜头 {i} 须提供 image 或 video 其中之一")
            continue
        shot["path"] = asset(shot.get("image") or shot.get("video"), f"镜头 {i}")
        if not isinstance(shot.get("caption", ""), str):
            raise ValueError(f"镜头 {i} 字幕须为文字")
    for key in ("subtitle", "narration", "bgm"):
        if board.get(key):
            board[key] = asset(board[key], key)
    effects = board.get("sfx", [])
    if not isinstance(effects, list) or not all(isinstance(fx, dict) for fx in effects):
        raise ValueError("sfx 须为音效列表")
    for i, fx in enumerate(effects, 1):
        fx["file"] = asset(fx.get("file"), f"音效 {i}")
    if missing:
        raise ValueError("待补素材：" + "、".join(missing))


def plan(shot, fps, mode, elapsed, frames):
    duration, audio = probe(shot["path"], "video")
    original = float(duration or 0) if shot.get("video") else 0
    if shot.get("video") and not original:
        raise ValueError("无法测得视频时长")
    seconds = number(shot.get("duration", original), "duration", 1 / fps)
    # Round cumulative boundaries to keep long sequences within half a frame.
    count = round((elapsed + seconds) * fps) - frames
    target = count / fps
    if mode not in MODES:
        raise ValueError("未知 pad_mode")
    if mode == "auto":
        mode = "stretch" if original * 1.5 >= target else "loop"
    audio_mode = shot.get("audio_mode", "dub")
    if audio_mode not in ("dub", "native"):
        raise ValueError("未知 audio_mode")
    if audio_mode == "native" and not audio:
        raise ValueError(f"{shot['path']} 缺少指定的原声")
    return seconds, count, original, mode, audio_mode == "native"


def segment(dest, path, size, fps, count, original, mode, native, motion):
    width, height = size
    length = count / fps
    inputs = [*LOCAL]
    audio = ["asetpts=PTS-STARTPTS"]
    scale = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )
    if not original:
        if motion == "static":
            video = f"{scale},fps={fps}:eof_action=pass"
        else:
            zoom = f"1+0.08*on/{count}"
            if motion in ("zoom-out", "zoom_out"):
                zoom = f"1.08-0.08*on/{count}"
            video = (
                f"{scale},zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':"
                f"d={count}:s={width}x{height}:fps={fps}"
            )
    else:
        if original < length and mode == "loop":
            inputs.extend(["-stream_loop", "-1"])
        factor = length / original if original < length and mode == "stretch" else 1
        video = f"setpts={factor}*(PTS-STARTPTS),fps={fps}:eof_action=pass,{scale}"
        if native and factor > 1:
            # Each atempo filter can slow playback to at most half speed.
            while factor > 2:
                audio.append("atempo=0.5")
                factor /= 2
            audio.append(f"atempo={1 / factor}")
    inputs.extend(["-i", path])
    if not native:
        inputs.extend(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"])
    encode(
        *inputs,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0" if native else "1:a:0",
        "-vf",
        f"{video},tpad=stop_mode=clone:stop_duration={length}",
        "-af",
        ",".join([*audio, "apad"]),
        "-t",
        str(length),
        "-c:v",
        "libx264",
        "-crf",
        "16",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        "-ar",
        "48000",
        "-ac",
        "2",
        dest,
    )


def timestamp(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return f"{minutes // 60:02}:{minutes % 60:02}:{ms // 1000:02},{ms % 1000:03}"


def subtitles(board, captions, work, size, args):
    if not board.get("subtitle") and not captions:
        return []
    if not re.fullmatch(r"[\w .-]+", args.sub_font):
        raise ValueError("字幕字体名称不合法")
    width, height = size
    font_size = number(
        args.sub_size if args.sub_size is not None else round(width * 0.05),
        "sub-size",
        1,
    )
    margin = number(
        args.sub_margin_v if args.sub_margin_v is not None else round(height * 0.07),
        "sub-margin-v",
    )
    style = (
        f"FontName={args.sub_font},FontSize={font_size * 288 / height:.2f},"
        f"MarginV={round(margin * 288 / height)},Outline=1,Shadow=0"
    )
    filters = []
    if board.get("subtitle"):
        suffix = board["subtitle"].suffix.lower()
        if suffix not in (".srt", ".vtt", ".ass", ".ssa"):
            raise ValueError("支持 srt、vtt、ass 或 ssa 字幕")
        filename = "dialogue" + suffix
        shutil.copyfile(board["subtitle"], work / filename)
        filters.append(f"subtitles={filename}:force_style='{style}'")
    if captions:
        (work / "captions.srt").write_text(
            "\n\n".join(captions) + "\n", encoding="utf-8"
        )
        position = ",Alignment=8" if filters else ""
        filters.append(f"subtitles=captions.srt:force_style='{style}{position}'")
    return ",".join(filters)


def finish(board, parts, length, filters, work, target):
    inputs, streams = [], []
    for i, part in enumerate(parts):
        inputs.extend(["-i", part])
        streams.append(f"[{i}:v][{i}:a]")
    graph = ["".join(streams) + f"concat=n={len(parts)}:v=1:a=1[video][base]"]
    sounds = ["[base]"]
    effects = list(board.get("sfx", []))
    for key, default in (("narration", 1), ("bgm", 0.18)):
        if board.get(key):
            effects.append(
                dict(
                    file=board[key],
                    volume=board.get(key + "_volume", default),
                    loop=key == "bgm",
                    narration=key == "narration",
                )
            )
    for i, effect in enumerate(effects, len(parts)):
        path = effect["file"]
        duration, _ = probe(path, "audio")
        if effect.get("narration") and float(duration or 0) > length + 0.05:
            raise ValueError("旁白长于画面，请调整分镜时长")
        start = number(effect.get("at", 0), "at")
        if start >= length:
            raise ValueError("音效起点超出画面")
        volume = number(effect.get("volume", 0.9), "volume")
        inputs.extend(LOCAL)
        if effect.get("loop"):
            inputs.extend(["-stream_loop", "-1"])
        inputs.extend(["-i", path])
        graph.append(f"[{i}:a]volume={volume},adelay={round(start * 1000)}:all=1[a{i}]")
        sounds.append(f"[a{i}]")
    graph.append(
        "".join(sounds) + f"amix=inputs={len(sounds)}:duration=first:normalize=0,"
        "alimiter=limit=0.98:latency=1[mix]"
    )
    if filters:
        graph.append("[video]" + filters + "[burned]")
    with atomic_output(target, overwrite=False) as staged:
        encode(
            *inputs,
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[burned]" if filters else "[video]",
            "-map",
            "[mix]",
            "-t",
            str(length),
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            staged,
            cwd=work,
        )
        measured, audio = probe(staged, "video")
        if not audio or abs(float(measured or 0) - length) > 0.06:
            raise ValueError("成片音轨或时长校验失败")


def checkpoint(args, target):
    if not (args.resume or args.checkpoint_from):
        return nullcontext()
    prior = (
        validate_output_path(args.checkpoint_from) if args.checkpoint_from else target
    )
    if (
        prior.relative_to(OUTPUTS_DIR).parts[0]
        != target.relative_to(OUTPUTS_DIR).parts[0]
    ):
        raise ValueError("检查点须在同一项目内")
    directory = prior.with_name(f".{prior.name}.shots")
    if directory.is_symlink() or any(
        (directory / name).is_symlink() for name in ("checkpoints.json", "writer.lock")
    ):
        raise ValueError("检查点目录及索引不可为符号链接")
    if args.checkpoint_from and not (directory / "checkpoints.json").is_file():
        raise ValueError("找不到指定版本的检查点")
    return ArtifactCheckpoints(directory)


def render(board, base, target, args, work):
    global FFMPEG
    if target.exists() or target.suffix.lower() != ".mp4":
        raise ValueError("请另选尚未使用的 .mp4 文件名")
    if not isinstance(board, dict) or not re.fullmatch(
        r"\d{1,4}x\d{1,4}", str(board.get("size"))
    ):
        raise ValueError("size 须为宽x高")
    size = tuple(map(int, board["size"].split("x")))
    fps = board.get("fps", 30)
    if (
        any(n % 2 or not 16 <= n <= 8192 for n in size)
        or type(fps) is not int
        or not 1 <= fps <= 120
    ):
        raise ValueError("画面宽高须为 16 至 8192 的偶数，帧率须为 1 至 120 的整数")
    load_assets(board, base)
    if board.get("subtitle") or any(s.get("caption") for s in board["shots"]):
        if b" subtitles " not in run(FFMPEG, "-hide_banner", "-filters"):
            full = Path("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg")
            if not full.is_file() or b" subtitles " not in run(
                full, "-hide_banner", "-filters"
            ):
                raise ValueError("烧录字幕需带 libass 的 FFmpeg")
            FFMPEG = str(full)
    version = run(FFMPEG, "-version").decode().splitlines()[0]
    elapsed = frames = reused = 0
    parts, captions = [], []
    with checkpoint(args, target) as cache:
        for index, shot in enumerate(board["shots"], 1):
            mode = args.pad_mode or shot.get("pad_mode", board.get("pad_mode", "auto"))
            seconds, count, original, mode, native = plan(
                shot, fps, mode, elapsed, frames
            )
            settings = dict(
                size=size,
                fps=fps,
                count=count,
                original=original,
                mode=mode,
                native=native,
                motion=shot.get("motion", "zoom-in"),
            )
            path = shot["path"]

            def produce(dest):
                segment(dest, path, **settings)

            if cache:

                def identity():
                    return fingerprint(
                        dict(render=settings, ffmpeg=version), [__file__, path]
                    )

                part, hit = cache.run(f"shot-{index}", identity, produce, suffix=".mkv")
                reused += hit
            else:
                part = work / f"{index}.mkv"
                produce(part)
            parts.append(part)
            start = frames / fps
            frames += count
            elapsed += seconds
            caption = shot.get("caption", "").strip()
            if caption:
                text = re.sub(r"[\r\n]+", "\n", caption)
                captions.append(
                    f"{index}\n{timestamp(start)} --> {timestamp(frames / fps)}\n{text}"
                )
        filters = subtitles(board, captions, work, size, args)
        finish(board, parts, frames / fps, filters, work, target)
    print(
        json.dumps(
            dict(
                output=str(target) if args.command == "assemble" else None,
                ok=True,
                shots=len(parts),
                reused=reused,
                duration=frames / fps,
            ),
            ensure_ascii=False,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("assemble", help="按分镜合成 MP4")
    build.add_argument("--storyboard", required=True, help="JSON 文件，- 表示标准输入")
    build.add_argument("--resume", action="store_true", help="保留并校验逐镜检查点")
    build.add_argument("--checkpoint-from", help="同一项目中已启用检查点的旧版输出路径")
    build.add_argument(
        "-o", "--output", required=True, help="outputs/<具体主题>/ 下的新文件"
    )
    build.add_argument("--sub-font", default="Noto Sans CJK SC")
    build.add_argument("--sub-size", type=int)
    build.add_argument("--sub-margin-v", type=int)
    build.add_argument("--pad-mode", choices=MODES)
    check = commands.add_parser("selftest", help="用临时色块检查合成和回读")
    check.set_defaults(resume=False, checkpoint_from=None, pad_mode=None)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="storyboard-") as directory:
            work = Path(directory).resolve()
            if args.command == "selftest":
                (work / "chip.ppm").write_bytes(
                    b"P6\n32 32\n255\n" + bytes([20, 80, 160]) * 1024
                )
                board = dict(size="160x120", shots=[dict(image="chip.ppm", duration=1)])
                render(board, work, work / "check.mp4", args, work)
            else:
                target = validate_output_path(args.output)
                if args.storyboard == "-":
                    render(json.load(sys.stdin), Path.cwd(), target, args, work)
                else:
                    story = source_path(args.storyboard).resolve()
                    render(
                        json.loads(story.read_text(encoding="utf-8-sig")),
                        story.parent,
                        target,
                        args,
                        work,
                    )
    except (
        ValueError,
        OSError,
        RuntimeError,
        OverflowError,
        TypeError,
        KeyError,
    ) as exc:
        parser.exit(1, f"合成未完成：{exc}\n")


if __name__ == "__main__":
    main()
