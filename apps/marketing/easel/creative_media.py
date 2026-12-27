"""Package only the time span authorized by the adopted run manifest."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from .capture_returns import inspect_media, media_info


def video_excerpt(content, seconds, *, speed=1.0, region=(0, 0, 100, 100)):
    details = media_info(content, display=True)
    start, end = seconds
    if details["kind"] != "video" or not (
        0 <= start < end <= details["duration"] + 0.001
    ):
        raise HTTPException(422, "作品视频片段超出原件实际时长")
    if not 0.5 <= speed <= 2:
        raise HTTPException(422, "镜头速度须在 0.5 至 2 倍之间")
    left, top, right, bottom = region
    if not (0 <= left < right <= 100 and 0 <= top < bottom <= 100):
        raise HTTPException(422, "请填写有效的取景矩形")
    width, height = details["width"], details["height"]
    # Chroma-subsampled frames require even boundaries. Keep the effective crop
    # in the manifest so reversing the mapping does not rely on rounded input.
    x, y, r, b = [int(value * side / 200) * 2 for value, side in
                  zip(region, (width, height, width, height))]
    if r <= x or b <= y:
        raise HTTPException(422, "取景范围不足两个像素")
    crop = f"crop={r-x}:{b-y}:{x}:{y}"
    scale = "scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2"
    with TemporaryDirectory(prefix="sm-creative-clip-") as temp:
        output = Path(temp) / "excerpt.mp4"
        # A trailing MP4 index requires seeking back in the upload. Keep input restricted
        # to stdin and let FFmpeg cache only the bounded bytes supplied here.
        command = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "cache,pipe",
            "-read_ahead_limit",
            "-1",
            "-format_whitelist",
            "mov,matroska,webm",
            "-i",
            "cache:pipe:0",
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-map_metadata",
            "-1",
            "-vf",
            f"trim=start={start}:end={end},setpts=(PTS-STARTPTS)/{speed},{crop},{scale}",
            "-af",
            f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS,atempo={speed}",
            "-fps_mode",
            "vfr",
            "-enc_time_base:v",
            "1:90000",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(output),
        ]
        try:
            inspect_media(command, content, 90)
        except subprocess.CalledProcessError as exc:
            raise HTTPException(422, "无法从授权时码生成可播放录像") from exc
        data = output.read_bytes()
        actual = media_info(data)
        if abs(actual["duration"] - (end - start) / speed) > 0.15:
            raise HTTPException(422, "生成录像与选定时段长度不符")
        actual.update(sourceSize=[width, height], cropPixels=[x, y, r, b],
                      region=[x / width, y / height, r / width, b / height],
                      requestedPercent=list(region), speed=speed)
        return data, actual
