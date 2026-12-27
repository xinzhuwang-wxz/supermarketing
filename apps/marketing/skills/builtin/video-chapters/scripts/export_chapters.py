#!/usr/bin/env python3
"""Export checked chapter timestamps and the unmodified ASR transcript."""

import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def timestamp(seconds):
    minutes, seconds = divmod(seconds, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def chapter_files(transcript, plan, platform):
    duration = transcript["duration_sec"]
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("转录缺少有效的原片时长")
    speech = [cue["text"].strip() for cue in transcript["segments"]]
    if not any(speech):
        raise ValueError("转录没有可用的对白，请先核对原片音轨")

    minimum = 3 if platform == "youtube" else 1
    if not isinstance(plan, list) or len(plan) < minimum:
        raise ValueError(f"所选格式至少需要 {minimum} 个章节")
    chapters = []
    for chapter in plan:
        start, title = chapter["start"], chapter["title"].strip()
        if type(start) is not int or start < 0:
            raise ValueError("章节起点使用非负整数秒")
        if not title or len(title.splitlines()) != 1:
            raise ValueError("每章需要一行标题")
        chapters.append({"start": start, "title": title})

    starts = [chapter["start"] for chapter in chapters]
    if starts[0] != 0:
        raise ValueError("首章应从 00:00 开始")
    lengths = [end - start for start, end in zip(starts, [*starts[1:], duration])]
    if min(lengths) <= 0:
        raise ValueError("章节须升序排列，末章起点须在原片以内")
    if platform == "youtube" and min(lengths) < 10:
        raise ValueError("YouTube 每章至少 10 秒，包括末章")

    return {
        "chapters.txt": "".join(
            f"{timestamp(chapter['start'])} {chapter['title']}\n" for chapter in chapters
        ),
        "chapters.json": json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        "transcript.txt": "\n".join(line for line in speech if line) + "\n",
    }


def export(directory, files):
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f"请为此版本选择新目录：{directory}")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".chapters-", dir=directory.parent) as temporary:
        build = Path(temporary) / "bundle"
        build.mkdir()
        for name, body in files.items():
            (build / name).write_text(body, encoding="utf-8")
        build.rename(directory)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--transcript", required=True, type=Path)
    cli.add_argument("--plan", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--platform", choices=("general", "youtube", "bilibili"), default="general")
    args = cli.parse_args()
    try:
        files = chapter_files(read_json(args.transcript), read_json(args.plan), args.platform)
        export(args.output, files)
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        cli.exit(1, f"未生成章节目录：{exc}\n")
    print(args.output)


if __name__ == "__main__":
    main()
