#!/usr/bin/env python3
"""Save video article paragraphs, transcript references, and actual sampled frames."""

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

shared = Path(__file__).resolve().parents[3] / "shared/scripts"
sys.path.insert(0, str(shared))
from artifact_checkpoints import file_digest  # noqa: E402
from output_paths import source_path, validate_project_dir  # noqa: E402


def nonempty(row, key):
    value = row[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 缺少可读文字")
    return value.strip()


def timestamp(seconds):
    minutes, millis = divmod(round(seconds * 1_000), 60_000)
    whole_seconds, fraction = divmod(millis, 1_000)
    return f"{minutes:02}:{whole_seconds:02}.{fraction:03}"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_cues(transcript):
    duration = transcript["duration_sec"]
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("转录的时长无效")
    cues = {}
    for segment in transcript["segments"]:
        index = segment["index"]
        start, stop = segment["start"], segment["end"]
        if type(index) is not int or index < 1 or index in cues:
            raise ValueError("转录片段编号重复或无效")
        if type(start) not in (float, int) or type(stop) not in (float, int) or not 0 <= start < stop <= duration:
            raise ValueError(f"转录片段 {index} 超出原时长")
        cues[index] = (start, stop, nonempty(segment, "text"))
    if not cues:
        raise ValueError("没有可引用的转录片段")
    return duration, cues


def render(plan, duration, cues):
    lines = [f"# {nonempty(plan, 'title')}", "", "正文依据下列转录时段。配图是各自标注时点的抽查画面。", ""]
    sections = plan["sections"]
    if not isinstance(sections, list) or not sections:
        raise ValueError("需要带转录依据的正文段落")
    for section in sections:
        references = section["cues"]
        if not isinstance(references, list) or not references or any(
            type(index) is not int or index not in cues for index in references
        ):
            raise ValueError("每段须引用有效的转录片段编号")
        evidence = "、".join(f"{timestamp(cues[i][0])}–{timestamp(cues[i][1])}" for i in references)
        lines.extend([f"## {nonempty(section, 'heading')}", "", nonempty(section, "body"), "",
                      f"语音依据 · {evidence}", ""])

    images = []
    for frame in plan.get("frames", []):
        at = frame["at"]
        if type(at) not in (int, float) or not 0 <= at < duration:
            raise ValueError("抽帧时间必须在原片范围内")
        label = nonempty(frame, "label")
        name = f"frame-{len(images) + 1:02d}.jpg"
        images.append((name, at))
        lines.extend([f"![抽查画面 {len(images)}](assets/{name})", "",
                      f"{timestamp(at)} 的抽查画面 · {label}", ""])
    return "\n".join(lines), images


def export(video, transcript_path, plan, directory):
    if file_digest(video) != plan["videoSha256"] or file_digest(transcript_path) != plan["transcriptSha256"]:
        raise ValueError("视频或转录摘要和文章方案不一致")
    duration, cues = source_cues(read_json(transcript_path))
    probe = subprocess.run(
        [sys.executable, str(shared / "video_ops.py"), "info", "-i", str(video)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    info = json.loads(probe.stdout)
    actual = info["duration_sec"]
    if not info.get("video") or not math.isfinite(actual) or actual <= 0:
        raise ValueError("原片没有可确认时长的视频轨")
    # An extracted audio track may differ by a fractional frame from the container.
    if any(end > actual + 0.1 for _, end, _ in cues.values()):
        raise ValueError("转录引用时间超出实际原片时长")
    text, images = render(plan, min(duration, actual), cues)
    if directory.exists() or directory.is_symlink():
        raise ValueError(f"请选择新的文章产物目录：{directory}")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".article-", dir=directory.parent) as temporary:
        bundle = Path(temporary) / "article"
        assets = bundle / "assets"
        assets.mkdir(parents=True)
        shutil.copyfile(transcript_path, assets / "transcript.json")
        (assets / "transcript.txt").write_text("\n".join(text for _, _, text in cues.values()) + "\n", encoding="utf-8")
        for name, at in images:
            output = assets / name
            subprocess.run([sys.executable, str(shared / "video_ops.py"), "frame", "-i", str(video),
                            "-o", str(output), "--time", str(at), "--width", "768"],
                           check=True, stdout=subprocess.DEVNULL)
            if not output.is_file() or not output.stat().st_size:
                raise ValueError(f"无法实际解码 {timestamp(at)} 的配图")
        (bundle / "article.md").write_text(text, encoding="utf-8")
        bundle.rename(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("video", "transcript", "plan", "output"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.output.parts[:1] == ("outputs",):
            args.output = validate_project_dir(args.output)
        export(source_path(args.video), source_path(args.transcript), read_json(source_path(args.plan)), args.output)
    except (OSError, KeyError, TypeError, ValueError, OverflowError, subprocess.SubprocessError) as error:
        parser.exit(1, f"视频文章未生成：{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
