"""Neutral media generated locally for crop and source-location checks."""

import shutil
import subprocess

import pytest
from fastapi import HTTPException

from easel.creative_lineage import material_uses
from easel.creative_media import video_excerpt


def test_cards_retain_actual_paragraphs_and_clip_coordinates():
    actual = dict(speed=1.5, region=[0, 0, 0.5, 1])
    clip = dict(fragment=1, seconds=[2, 4], actual=actual)
    body = dict(cardPositions={"first": 1, "second": 2, "removed": 1},
                materials=dict(footage=[clip]))
    files = {key: {} for key in ("photo", "detail", "first", "second", "video-1")}
    uses = {row["key"]: row for row in material_uses(body, files)}
    assert uses["photo"]["paragraphs"] == {"first": 1}
    assert uses["detail"]["paragraphs"] == {"second": 2}
    assert uses["video-1"]["movie"] == actual
    assert uses["video-1"]["seconds"] == [2, 4]


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Media tools unavailable")
def test_actual_recut_respects_selected_span_and_crop(tmp_path):
    clip = tmp_path / "pattern.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x120:rate=30:duration=2", "-c:v", "libx264",
                    "-movflags", "+faststart", str(clip)], check=True, timeout=30)
    data = clip.read_bytes()
    output, actual = video_excerpt(data, (0.25, 1.75), speed=1.5, region=(25, 0, 75, 100))
    assert output and actual["duration"] == pytest.approx(1, abs=0.15)
    assert actual["cropPixels"] == [40, 0, 120, 120]
    assert actual["region"] == [0.25, 0, 0.75, 1]
    with pytest.raises(HTTPException):
        video_excerpt(data, (0, 3))
