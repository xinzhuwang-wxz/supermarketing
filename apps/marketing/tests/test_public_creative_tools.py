"""Offline public CLI contracts, using only generated test patterns and silence."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import pytest

BUILTIN = Path(__file__).resolve().parents[1] / "skills/builtin"
EXPORT = BUILTIN / "style-transfer/scripts/export_variants.py"
BUILD = BUILTIN / "auto-short-video/scripts/assemble.py"


def invoke(root, script, *args, success=True, stdin=None):
    env = dict(
        os.environ,
        EASEL_ROOT=str(root),
        SUPERMARKETING_OUTPUTS_DIR=str(root / "outputs"),
    )
    result = subprocess.run(
        [sys.executable, "-B", script, *args],
        cwd=root,
        env=env,
        text=True,
        input=stdin,
        capture_output=True,
        timeout=45,
    )
    assert (result.returncode == 0) == success, result.stderr or result.stdout
    return result.stdout if success else result.stderr + result.stdout


def test_review(tmp_path):
    source = "观察 3 颗星。\n\n“晴天”"
    doc = dict(
        source=source,
        style="简洁",
        expectedCount=2,
        preserve=["“晴天”"],
        unsupportedPhrases=["保证"],
        variants=[
            dict(body="“晴天”可见 3 颗星。", editNote="前置"),
            dict(body="见 3 颗星，记作“晴天”。"),
        ],
    )
    path = tmp_path / "input.json"
    path.write_text(json.dumps(doc))
    args = ("--input", path, "--output", "draft.md", "--receipt")
    result = json.loads(invoke(tmp_path, EXPORT, *args))
    draft = Path(result["output"])
    before = draft.read_text()
    assert result["ok"] and source in before and "前置" in before
    assert all(v["body"] in before for v in doc["variants"])
    assert not json.loads(invoke(tmp_path, EXPORT, *args, success=False))["ok"]
    assert draft.read_text() == before
    for body in (
        source,
        "观察3颗星。“晴天”",
        doc["variants"][0]["body"],
        "保证有3颗星“晴天”",
        "见4颗星“晴天”",
        "只见3颗星",
    ):
        doc["variants"][1]["body"] = body
        path.write_text(json.dumps(doc))
        invoke(tmp_path, EXPORT, "--input", path, "--output", "bad.md", success=False)
        assert not (tmp_path / "bad.md").exists()


def test_missing_and_unsafe(tmp_path):
    args = ("assemble", "--storyboard", "-", "-o")
    board = json.dumps(
        dict(size="160x120", shots=[dict(image="absent"), dict(video="missing")])
    )
    msg = invoke(
        tmp_path, BUILD, *args, "outputs/星空/clip.mp4", success=False, stdin=board
    )
    assert "镜头 1" in msg and "镜头 2" in msg
    msg = invoke(tmp_path, BUILD, *args, "clip.mp4", success=False, stdin=board)
    assert "输出" in msg
    assert not (tmp_path / "clip.mp4").exists()


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg"
)
def test_movie(tmp_path):
    invoke(tmp_path, BUILD, "selftest")
    root = tmp_path / "outputs/星空"
    root.mkdir(parents=True)
    chip = root / "chip.ppm"
    chip.write_bytes(b"P6\n32 32\n255\n" + bytes([255, 0, 0]) * 1024)
    with wave.open(str(root / "quiet.wav"), "wb") as sound:
        sound.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        sound.writeframes(bytes(8000))
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=160x120:r=30",
            "-i",
            root / "quiet.wav",
            "-t",
            "0.3",
            root / "blue.mp4",
        ],
        check=True,
    )
    board = dict(
        size="160x120",
        narration="quiet.wav",
        bgm="quiet.wav",
        sfx=[dict(file="quiet.wav", at=0.25, volume=0.6)],
        pad_mode="trim",
        shots=[
            dict(image="chip.ppm", duration=0.5, motion="static"),
            dict(video="blue.mp4", duration=0.5, audio_mode="native"),
        ],
    )
    path = root / "board.json"
    path.write_text(json.dumps(board))
    args = ("assemble", "--storyboard", path, "--resume", "-o")
    first = root / "first.mp4"
    assert json.loads(invoke(tmp_path, BUILD, *args, first))["reused"] == 0
    for mode in ("stretch", "loop", "freeze", "auto"):
        alt = invoke(tmp_path, BUILD, *args, root / f"{mode}.mp4", "--pad-mode", mode)
        assert json.loads(alt)["duration"] == 1
    before = first.read_bytes()
    invoke(tmp_path, BUILD, *args, first, success=False)
    assert first.read_bytes() == before
    for at, expected in (("0.2", 0), ("0.8", 2)):
        rgb = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                at,
                "-i",
                first,
                "-frames:v",
                "1",
                "-vf",
                "scale=1:1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert rgb[expected] > 200
    reuse = ("--checkpoint-from", first)
    assert (
        json.loads(invoke(tmp_path, BUILD, *args, root / "second.mp4", *reuse))[
            "reused"
        ]
        == 2
    )
    chip.write_bytes(b"P6\n32 32\n255\n" + bytes([0, 255, 0]) * 1024)
    assert (
        json.loads(invoke(tmp_path, BUILD, *args, root / "third.mp4", *reuse))["reused"]
        == 1
    )
    for artifact in (root / ".first.mp4.shots").glob("*.mkv"):
        artifact.write_bytes(b"damaged")
    assert (
        json.loads(invoke(tmp_path, BUILD, *args, root / "fourth.mp4", *reuse))[
            "reused"
        ]
        == 0
    )
    invoke(tmp_path, BUILD, *args, "outputs/日出/other.mp4", *reuse, success=False)


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg"
)
def test_subtitles(tmp_path):
    if (
        b" subtitles "
        not in subprocess.check_output(["ffmpeg", "-hide_banner", "-filters"])
        and not Path("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg").is_file()
    ):
        pytest.skip("needs libass")
    (tmp_path / "sample.srt").write_text("1\n00:00:00,000 --> 00:00:00,400\nMoon\n")
    (tmp_path / "sky.ppm").write_bytes(b"P6\n32 32\n255\n" + bytes(3072))
    story = dict(
        size="320x240",
        subtitle="sample.srt",
        shots=[dict(image="sky.ppm", duration=0.5, caption="Sky")],
    )
    output = tmp_path / "outputs/星空/caption.mp4"
    invoke(
        tmp_path,
        BUILD,
        "assemble",
        "--storyboard",
        "-",
        "-o",
        output,
        "--sub-font",
        "Arial",
        "--sub-size",
        "18",
        "--sub-margin-v",
        "14",
        stdin=json.dumps(story),
    )
    frame = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            output,
            "-frames:v",
            "1",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert max(frame[:38400]) > 150 and max(frame[38400:]) > 150


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg"
)
def test_interrupted_assembly(tmp_path):
    chip = tmp_path / "chip.ppm"
    chip.write_bytes(b"P6\n32 32\n255\n" + bytes(3072))
    bad = tmp_path / "unfinished.mp4"
    bad.write_bytes(b"unfinished")
    target = tmp_path / "outputs/星图/check.mp4"
    shot = dict(image="chip.ppm", duration=0.5)
    story = dict(size="160x120", shots=[shot, dict(video=bad.name)])
    args = ("assemble", "--storyboard", "-", "--resume", "-o", target)
    invoke(tmp_path, BUILD, *args, stdin=json.dumps(story), success=False)
    assert not target.exists() and bad.read_bytes() == b"unfinished"
    story["shots"][1] = shot
    result = json.loads(invoke(tmp_path, BUILD, *args, stdin=json.dumps(story)))
    assert result["reused"] == 1 and target.exists()


def test_protect_source_and_strict_count(tmp_path):
    path = tmp_path / "versions.json"
    for count in (True, 2, 1):
        doc = dict(
            source="今天晴天",
            style="简洁",
            expectedCount=count,
            variants=[dict(body="今晴")],
        )
        before = json.dumps(doc)
        path.write_text(before)
        target = path if type(count) is int and count == 1 else tmp_path / "invalid.md"
        invoke(tmp_path, EXPORT, "--input", path, "--output", target, success=False)
        assert path.read_text() == before and not (tmp_path / "invalid.md").exists()
