"""Local measurements keyed by immutable bytes and method. No inferred subjects."""

from io import BytesIO
import json
import math
import subprocess
from time import monotonic
from uuid import uuid4
import wave

from fastapi import HTTPException
from PIL import Image, ImageChops, ImageStat, __version__ as pillow_version

from . import asset_knowledge
from .shared_objects import load_blob

SPEC = "local-media-v1"
PARAMETERS = "long-edge-512 / 3 x 8s"
MODEL = f"Pillow/{pillow_version} + ffprobe + wave"


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS media_measurement(
          analysis TEXT PRIMARY KEY REFERENCES parse, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS media_failure(
          asset TEXT PRIMARY KEY REFERENCES asset, spec TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS media_recheck(
          command TEXT PRIMARY KEY REFERENCES asset_command, asset TEXT REFERENCES asset,
          account TEXT, generation INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS recheck_by_asset ON media_recheck(asset,account,generation);
        CREATE TABLE IF NOT EXISTS asset_intake(
          signature TEXT PRIMARY KEY, asset TEXT NOT NULL REFERENCES asset);
    """)


def measurement(db, digest):
    row = db.execute(
        """SELECT p.id,p.summary,m.body FROM parse p JOIN media_measurement m ON m.analysis=p.id
        WHERE p.digest=? AND p.model=? AND p.parameters=? AND p.spec=?""",
        (digest, MODEL, PARAMETERS, SPEC),
    ).fetchone()
    return {"id": row[0], "summary": row[1], **json.loads(row[2])} if row else None


def failure(db, asset_id):
    row = db.execute(
        "SELECT reason FROM media_failure WHERE asset=? AND spec=?", (asset_id, SPEC)
    ).fetchone()
    return row[0] if row else None


def image_metrics(content):
    with Image.open(BytesIO(content)) as image:
        if image.width * image.height > 40_000_000:
            raise HTTPException(422, "图像超过四千万像素，请上传缩小的派生文件")
        width, height = image.size
        image.thumbnail((512, 512))
        gray = image.convert("L")
        # Mean absolute differences along both axes measure contrast at edges.
        differences = []
        for dx, dy in ((1, 0), (0, 1)):
            w, h = gray.width - dx, gray.height - dy
            if w > 0 and h > 0:
                diff = ImageChops.difference(
                    gray.crop((0, 0, w, h)), gray.crop((dx, dy, w + dx, h + dy))
                )
                differences.append(ImageStat.Stat(diff).mean[0])
        score = round(sum(differences) / len(differences), 2) if differences else None
        return {
            "kind": "image",
            "codec": image.format,
            "width": width,
            "height": height,
            "edgeContrast": score,
            "brightness": round(ImageStat.Stat(gray).mean[0], 2),
            "segments": [],
        }


def tracks(content):
    from .capture_returns import inspect_media

    if content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        with wave.open(BytesIO(content), "rb") as audio:
            return {
                "kind": "audio",
                "codec": "PCM",
                "audio": ["PCM"],
                "sampleRate": audio.getframerate(),
                "channels": audio.getnchannels(),
                "duration": audio.getnframes() / audio.getframerate(),
            }
    result = inspect_media(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-format_whitelist",
            "mov,matroska,webm,mp3",
            "-show_entries",
            "format=duration:stream=codec_name,codec_type,width,height,avg_frame_rate,duration,channels,sample_rate",
            "-of",
            "json",
            "pipe:0",
        ],
        content,
        15,
    )
    obj = json.loads(result.stdout)
    video = next((s for s in obj["streams"] if s["codec_type"] == "video"), None)
    audio = [s for s in obj["streams"] if s["codec_type"] == "audio"]
    primary = video or audio[0]
    info = {
        "kind": "video" if video else "audio",
        "codec": primary["codec_name"],
        "duration": float(primary.get("duration") or obj["format"]["duration"]),
        "audio": [s["codec_name"] for s in audio],
    }
    if video:
        info.update(
            width=video["width"],
            height=video["height"],
            fps=video.get("avg_frame_rate"),
        )
    if audio:
        info.update(
            channels=audio[0].get("channels"), sampleRate=audio[0].get("sample_rate")
        )
    return info


def analyze(content):
    try:
        try:
            data = image_metrics(content)
        except (OSError, Image.DecompressionBombError):
            data = tracks(content)
            duration = data["duration"]
            if not math.isfinite(duration) or duration < 0.001:
                raise ValueError
            # These are review windows, never claims about detected shot boundaries.
            span = min(8, duration / 3)
            data["segments"] = [
                [round(start, 6), round(start + span, 6)]
                for start in (0, (duration - span) / 2, duration - span)
            ]
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ZeroDivisionError,
        EOFError,
        wave.Error,
        subprocess.CalledProcessError,
    ) as error:
        raise HTTPException(
            422,
            "原件已保存，无法读取媒体轨道或时长。请检查编码或补充可解码的派生文件。",
        ) from error
    return data


def summarize(data):
    parts = [data["codec"]]
    if "width" in data:
        parts.append(f"{data['width']} × {data['height']}")
    if data["kind"] == "image":
        parts.append(f"平均亮度 {data['brightness']}/255")
        if data["edgeContrast"] is not None:
            parts.append(f"边缘对比度 {data['edgeContrast']}/255")
    else:
        parts.extend([f"{data['duration']:.3f} 秒", f"{len(data['audio'])} 条音轨"])
        if data.get("fps") and data["fps"] != "0/0":
            parts.append(data["fps"] + " 帧/秒")
        if data["audio"]:
            parts.append("、".join(data["audio"]))
        if data.get("sampleRate"):
            parts.append(f"{data['sampleRate']} Hz · {data['channels']} 声道")
    return " · ".join(parts)


def inspect(directory, request, asset_id, baseline):
    from . import sku_library as sku

    def verify(db, account):
        asset = sku.allow(db, asset_id, "research", account)
        if baseline.assetVersion != asset[
            "version"
        ] or baseline.accessVersion != asset_knowledge.access_version(db, asset):
            raise HTTPException(409, "素材或授权已变更，请重新读取")
        return asset

    with asset_knowledge.scope(directory, request, baseline) as (db, account, _):
        asset = verify(db, account)
        digest = asset["digest"]
        content = load_blob(db, "blob", digest)
        cached = measurement(db, digest)
        if cached:
            return cached
    # Keep account and SKU writes available while the decoder runs.
    try:
        data = analyze(content)
    except HTTPException as error:
        with asset_knowledge.scope(directory, request, baseline) as (db, account, _):
            verify(db, account)
            if not measurement(db, digest):
                db.execute(
                    "INSERT OR REPLACE INTO media_failure VALUES(?,?,?)",
                    (asset_id, SPEC, error.detail),
                )
        raise
    with asset_knowledge.scope(directory, request, baseline) as (db, account, _):
        current = verify(db, account)
        if current["digest"] != digest:
            raise HTTPException(409, "原件已变化，请重新读取")
        cached = measurement(db, digest)
        if cached:
            return cached
        db.execute("DELETE FROM media_failure WHERE asset=?", (asset_id,))
        key = str(uuid4())
        db.execute(
            "INSERT INTO parse VALUES(?,?,?,?,?,?)",
            (key, digest, MODEL, PARAMETERS, SPEC, summarize(data)),
        )
        db.execute("INSERT INTO media_measurement VALUES(?,?)", (key, json.dumps(data)))
        return measurement(db, digest)


def history(db, asset_id, account, generation):
    return [
        {**json.loads(row[0]), "created": row[1]}
        for row in db.execute(
            """SELECT c.receipt,r.created FROM media_recheck r
               JOIN asset_command c ON c.id=r.command
               WHERE r.asset=? AND r.account IS ? AND r.generation IS ?
               ORDER BY r.rowid DESC LIMIT 20""",
            (asset_id, account, generation),
        )
    ]


def reanalyze(directory, request, asset_id, baseline):
    """Repeat local measurement without replacing the shared immutable parse or human evidence."""
    from . import asset_search, sku_library as sku

    def verify(db, account):
        asset = sku.allow(db, asset_id, "research", account)
        if (baseline.assetVersion != asset["version"]
                or baseline.accessVersion != asset_knowledge.access_version(db, asset)):
            raise HTTPException(409, "素材或授权已变更，请重新读取")
        return asset

    key = str(baseline.commandId)
    with asset_knowledge.scope(directory, request, baseline) as (db, account, _):
        asset = verify(db, account)
        digest = asset["digest"]
        if db.execute("SELECT 1 FROM asset_command WHERE id=?", (key,)).fetchone():
            return asset_knowledge.commit(db, asset, baseline, baseline, lambda: {})
        content = load_blob(db, "blob", digest)

    started = monotonic()
    data = analyze(content)
    elapsed = round((monotonic() - started) * 1000, 2)

    with asset_knowledge.scope(directory, request, baseline) as (db, account, generation):
        current = verify(db, account)
        if current["digest"] != digest:
            raise HTTPException(409, "原件已变化，请重新读取")
        sku.verify_source_bytes(db, current)

        def save():
            prior = measurement(db, digest)
            if not prior:
                raise HTTPException(409, "请先完成本版技术分析")
            active = sku.fragments(db, asset_id, "research", account)
            return {
                "analysisId": prior["id"],
                "model": MODEL,
                "spec": SPEC,
                "parameters": PARAMETERS,
                "summary": summarize(data),
                "matches": data == {k: v for k, v in prior.items() if k not in ("id", "summary")},
                "segments": data["segments"],
                "elapsedMs": elapsed,
                "externalCostCents": 0,
                "corrections": [e["version"] for e in active if e.get("supersedes")],
                "indexVersion": asset_search.version(db, current, account, generation, rebuild=True),
            }

        receipt = asset_knowledge.commit(db, current, baseline, baseline, save)
        db.execute(
            """INSERT OR IGNORE INTO media_recheck(command,asset,account,generation)
               VALUES(?,?,?,?)""",
            (key, asset_id, account, generation),
        )
        return receipt
