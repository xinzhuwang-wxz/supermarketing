"""Private one-shot speech requests. Only local assembly may be repeated freely."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager

if __package__:
    from .artifact_checkpoints import atomic_output, file_digest, fingerprint
    from .model_registry import env_aliases, provider_required_env
else:
    from artifact_checkpoints import atomic_output, file_digest, fingerprint
    from model_registry import env_aliases, provider_required_env

# Reserved for a child process that can prove it never dispatched.
NOT_SUBMITTED = 20


class SpeechError(ValueError):
    pass


class Unsubmitted(SpeechError):
    pass


def require_audio_tools():
    if not shutil.which("ffmpeg"):
        raise SpeechError("缺少 ffmpeg，无法校验音频。请先配置媒体工具。")


def require_format(kind):
    demux = {
        "wav": "wav",
        "mp3": "mp3",
        "m4a": "mov",
        "aac": "aac",
        "opus": "ogg",
        "ogg": "ogg",
        "flac": "flac",
    }.get(kind)
    if not demux:
        raise SpeechError("音频格式不受支持，请使用 mp3、wav、m4a、aac、ogg、opus 或 flac。")
    return demux


def validate_audio(path: Path, fmt=None):
    """Force an audio demuxer, decode the entire track, and require actual samples."""
    require_audio_tools()
    demux = require_format(fmt or path.suffix.lower().lstrip("."))
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise SpeechError("未取得有效音频。")
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-f",
        demux,
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-progress",
        "pipe:1",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode or not any(
        line.startswith("out_time_us=") and line[12:].isdigit() and int(line[12:]) > 0
        for line in proc.stdout.splitlines()
    ):
        raise SpeechError("音频格式不符、损坏或无可播放的样本，未写入目标文件。")


def _configuration(provider):
    aliases = env_aliases("voice")
    keys = provider_required_env("voice").get(provider, ())
    return {
        key: next(
            (
                os.environ[name].strip()
                for name in (key, *aliases.get(key, ()))
                if os.environ.get(name, "").strip()
            ),
            "",
        )
        for key, _ in keys
    }


def _store():
    # CLI launches outside the app directory (including delegated DSH commands).
    app = Path(__file__).resolve().parents[3]
    if str(app) not in sys.path:
        sys.path.insert(0, str(app))
    from easel.media_tasks import MediaTasks, _managed_store
    from easel.operating_accounts import AccountDirectory

    store = _managed_store()
    if store:
        return store
    # Standalone calls use the same operations mount as the product.
    operations = AccountDirectory(app).root
    return MediaTasks(
        app, Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or app / "outputs"), operations
    )


def _signature(store, fields):
    return store.profile(json.dumps(fields, sort_keys=True))


def acknowledge_line(output, provider):
    """A CLI child hands off a verified MP3 even if the parent loses its exit status."""
    if not re.fullmatch(r"[0-9a-f]{64}\.mp3", output.name):
        return
    store = _store()
    if output.parent.resolve() != (store.directory / "speech").resolve():
        return
    from easel.recovery import write_json

    digest = file_digest(output)
    profile = store.profile([provider, _configuration(provider)])
    proof = store.profile(["delivered", output.stem, profile, digest])
    write_json(output.with_suffix(".delivered"), {"proof": proof})


def _delivered(store, path, profile):
    receipt = path.with_suffix(".delivered")
    clip = path.with_suffix(".mp3")
    if not receipt.is_file() or not clip.is_file() or receipt.is_symlink() or clip.is_symlink():
        return None
    digest = file_digest(clip)
    expected = store.profile(["delivered", path.stem, profile, digest])
    if json.loads(receipt.read_text(encoding="utf-8")) != {"proof": expected}:
        return None
    validate_audio(clip)
    return digest


@contextmanager
def _operation(kind, provider, payload):
    store = _store()
    from easel.file_lock import FileLock
    from easel.recovery import write_json
    from easel.recovery_fence import require_dispatch, running_writer
    from fastapi import HTTPException

    key = fingerprint({"kind": kind, "payload": payload})
    operations = store.directory.parent
    directory = store.directory / "speech"
    try:
        with running_writer(operations):
            store.require_outputs()
            if directory.is_symlink() or store.directory.is_symlink():
                raise SpeechError("语音记录目录已改变。")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = directory / (key + ".json")
            lock = path.with_suffix(".lock")
            if lock.is_symlink() or path.is_symlink():
                raise SpeechError("语音记录路径已改变。")
            with FileLock(lock):
                profile = store.profile([provider, _configuration(provider)])
                identity = {"id": key, "kind": kind, "provider": provider, "profile": profile}

                def save(state, **fields):
                    data = {**identity, "state": state, **fields}
                    write_json(path, {**data, "signature": _signature(store, data)})

                previous = None
                if path.exists():
                    previous = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(previous, dict) or previous.pop("signature", None) != _signature(
                        store, previous
                    ):
                        raise SpeechError(f"本机语音回执不完整，请核对原请求 {key}。")
                    if previous["state"] != "unsubmitted" and any(
                        previous.get(k) != v for k, v in identity.items()
                    ):
                        raise SpeechError(f"语音服务或配置已改变，请先核对原请求 {key}，不会改送。")
                    if previous["state"] == "unsubmitted":
                        previous = None
                    elif previous["state"] != "completed":
                        delivered = kind in ("narration", "dialogue") and _delivered(store, path, profile)
                        if not delivered:
                            raise SpeechError(
                                f"语音请求 {key} 受理或计费待核实，请查原服务商记录。已暂停重发。"
                            )
                        save("completed", digests=[delivered])
                        previous = {"digests": [delivered]}
                if previous is None:
                    require_dispatch(operations)
                    save("outcome_unknown")
                try:
                    yield path, previous, save
                except Unsubmitted:
                    if previous is None:
                        save("unsubmitted")
                    raise
    except HTTPException as exc:
        raise SpeechError(str(exc.detail)) from None
    except SpeechError:
        raise
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        raise SpeechError(f"语音请求 {key} 未完成，请核对原操作及本机文件，勿重复提交。") from exc


def automatic_route(payload, provider, voice, *, allow_edge, fallback=False):
    # A change to an environment default is not a new user request.
    expected = fingerprint({"provider": provider, "voice": voice})
    with _operation("route", "auto", payload) as (_, previous, save):
        if previous and previous["result"] != expected:
            raise SpeechError("原配音服务或默认音色已改变，请先核实原请求。")
        if fallback or (previous and previous.get("fallback")):
            if not allow_edge:
                raise SpeechError("原请求已选用 Edge，请按原命令核对结果。")
            if fallback:
                save("completed", result=expected, fallback=True)
            return "edge"
        if not previous:
            save("completed", result=expected)
        return provider


def value(kind, provider, payload, produce):
    """Persist a provider file/voice ID or an automatic engine selection."""
    with _operation(kind, provider, payload) as (path, previous, save):
        if previous:
            return previous["result"]
        result = produce(path.stem)
        if not isinstance(result, str) or not result.strip():
            raise SpeechError("未取得原服务的有效回执，已暂停重发。")
        save("completed", result=result)
        return result


def audio(kind, provider, payload, destination, produce, *, subtitle=None):
    """Persist validated audio before delivery. Unknown results never re-enter produce."""
    require_audio_tools()
    require_format(destination.suffix.lower().lstrip(".") or "mp3")
    with _operation(kind, provider, payload) as (path, previous, save):
        audio_path = path.with_suffix(destination.suffix or ".mp3")
        pairs = [(audio_path, destination)]
        if subtitle:
            pairs.append((path.with_suffix(".srt"), subtitle))
        if previous:
            for (source, _), digest in zip(pairs, previous["digests"], strict=True):
                if source.is_symlink() or not source.is_file() or file_digest(source) != digest:
                    raise SpeechError(f"原语音素材损坏或缺失，已暂停重发。请核对 {path.stem}。")
        else:
            if any(src.is_symlink() or src.exists() for src, _ in pairs):
                raise SpeechError("已有语音文件缺少完整回执，已暂停重发。")
            if subtitle:
                produce(audio_path, pairs[1][0])
            else:
                produce(audio_path)
            validate_audio(audio_path)
            for source, _ in pairs:
                if source.is_symlink() or not source.is_file() or not source.stat().st_size:
                    raise SpeechError("音轨或字幕不完整，请核对原请求。")
                source.chmod(0o600)
            save("completed", digests=[file_digest(src) for src, _ in pairs])
        for source, target in pairs:
            if target.is_symlink() or (
                previous and target.exists() and file_digest(target) != file_digest(source)
            ):
                raise SpeechError("目标已有不同内容，请先保留或移开该文件，再取回原语音。")
        for source, target in pairs:
            if not previous or not target.exists():
                with atomic_output(target) as staged:
                    shutil.copyfile(source, staged)


def sample_digest(data):
    return hashlib.sha256(data).hexdigest()
