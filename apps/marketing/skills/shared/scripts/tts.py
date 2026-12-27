#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""tts.py — 文字转语音（TTS）配音的确定性封装（subprocess 调 edge-tts）。

用 edge-tts（微软 Edge 在线 TTS 服务）把文本合成为语音，供 tts-voiceover 等
"配音 / 口播 / 旁白"类 SKILL 使用。avoiding 每次现场即兴拼命令导致参数写错、
静默失败、难以复现。合成后的语音可再交给 audio_ops.py / video_ops.py 做混音。

依赖：
    - edge-tts（`pip install edge-tts`，命令 `edge-tts`，微软在线 TTS，需外网）
    - 网络代理：edge-tts 走微软服务器，内网环境需设置
        export https_proxy=http://host:port http_proxy=http://host:port
      脚本会自动读环境变量代理并透传给 edge-tts（也可用 --proxy 覆盖）。
    - ffmpeg（在线音频校验必需）/ ffprobe（时长探测）：--format wav/m4a 转码 + selftest 校验时长。

子命令（每个都支持 -h 查看参数）：
    speak      合成语音：--text/--file → --output（默认 mp3，可转 wav/m4a）
    voices     列出常用中文音色（zh-CN / zh-TW / zh-HK）

用法示例：
    tts.py speak --text "配音测试，你好" -o out.mp3
    tts.py speak --file script.txt -o out.mp3 --voice zh-CN-YunxiNeural --rate +10%
    tts.py speak --text "……" -o out.mp3 --subtitle out.srt   # 同时出字幕
    tts.py speak --text "……" -o out.wav --format wav          # 转 wav（需 ffmpeg）
    tts.py voices
    tts.py --selftest
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import NoReturn

if __package__:
    from . import _voice_recovery as recovery
else:
    import _voice_recovery as recovery

# ── 常用中文音色（名称 → 简介）───────────────────────────────────────
# edge-tts --list-voices 里 zh- 开头的一批，挑最常用、素质好的列出。
COMMON_ZH_VOICES: list[tuple[str, str]] = [
    ("zh-CN-XiaoxiaoNeural", "晓晓 · 女声，温暖亲和，通用首选（默认）"),
    ("zh-CN-XiaoyiNeural", "晓伊 · 女声，活泼年轻，适合口播/种草"),
    ("zh-CN-YunxiNeural", "云希 · 男声，清朗自然，适合旁白/解说"),
    ("zh-CN-YunyangNeural", "云扬 · 男声，专业沉稳，适合新闻/播报"),
    ("zh-CN-YunjianNeural", "云健 · 男声，浑厚有力，适合体育/激情内容"),
    ("zh-CN-YunxiaNeural", "云夏 · 男童声，可爱，适合儿童/趣味内容"),
    ("zh-CN-liaoning-XiaobeiNeural", "晓北 · 女声，东北口音，方言趣味"),
    ("zh-CN-shaanxi-XiaoniNeural", "晓妮 · 女声，陕西口音，方言趣味"),
    ("zh-TW-HsiaoChenNeural", "曉臻 · 台湾女声，繁体/台式发音"),
    ("zh-TW-YunJheNeural", "雲哲 · 台湾男声，繁体/台式发音"),
    ("zh-HK-HiuMaanNeural", "曉曼 · 香港女声，粤语"),
    ("zh-HK-WanLungNeural", "雲龍 · 香港男声，粤语"),
]

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
EDGE_VOICE_NAME = re.compile(
    r"[a-z]{2,3}-[A-Z]{2}-(?:[a-z0-9]+-)*[A-Za-z0-9]+Neural"
    r"|Microsoft Server Speech Text to Speech Voice \([a-z]{2,3}-[A-Z]{2}, [A-Za-z0-9]+Neural\)"
)


# ── 基础设施 ────────────────────────────────────────────────────────
def _die(msg: str, code: int = 1) -> NoReturn:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _edge_tts_bin() -> str:
    """定位 edge-tts 命令；找不到给清晰安装提示。"""
    if executable := shutil.which("edge-tts"):
        return executable
    _die(
        "未找到 edge-tts 命令。请安装：`pip install edge-tts`，"
        "或确认它在 PATH 中。",
        code=3,
    )


def _env_proxy() -> str | None:
    """从环境变量取外网代理（edge-tts 需访问微软服务器）。"""
    for k in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY"):
        v = os.environ.get(k)
        if v:
            return v
    return None


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _probe_duration(path: Path) -> float:
    """ffprobe 取时长（秒）；无 ffprobe 或失败返回 -1。"""
    if shutil.which("ffprobe") is None:
        return -1.0
    cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return -1.0
    try:
        return float(json.loads(proc.stdout).get("format", {}).get("duration", 0) or 0)
    except (json.JSONDecodeError, ValueError):
        return -1.0


def _read_text(args) -> str:
    if args.file:
        p = Path(args.file).expanduser()
        if not p.is_file():
            _die(f"文本文件不存在: {p}", code=2)
        text = p.read_text(encoding="utf-8")
    else:
        text = args.text or ""
    text = text.strip()
    if not text:
        _die("待合成文本为空（--text 或 --file 至少给一个非空内容）", code=2)
    return text


def _run_edge_tts(
    text: str,
    media_out: Path,
    *,
    voice: str,
    rate: str | None,
    volume: str | None,
    pitch: str | None,
    subtitle: Path | None,
    proxy: str | None,
) -> None:
    """调 edge-tts 把 text 合成到 media_out（mp3）。"""
    binp = _edge_tts_bin()
    cmd = [binp, "--voice", voice, "--write-media", str(media_out)]
    # 长文本走 --file，避免 argv 过长 / 换行 / shell 转义问题。
    with tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    ) as tf:
        tf.write(text)
        text_file = tf.name
    cmd += ["--file", text_file]
    # 用等号形式传参，避免负值（如 -5%）被 edge-tts 的 argparse 误判为选项。
    if rate:
        cmd += [f"--rate={rate}"]
    if volume:
        cmd += [f"--volume={volume}"]
    if pitch:
        cmd += [f"--pitch={pitch}"]
    if subtitle:
        cmd += ["--write-subtitles", str(subtitle)]
    proxy = proxy or _env_proxy()
    if proxy:
        cmd += ["--proxy", proxy]

    print("  $ " + " ".join(cmd[:-1] + ["<代理>"] if proxy else cmd), file=sys.stderr)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        _die("edge-tts 合成超时（>300s）。文本过长或网络不通，请重试或分段。", code=4)
    finally:
        try:
            os.unlink(text_file)
        except OSError:
            pass

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        hint = ""
        low = err.lower()
        if any(k in low for k in ("timed out", "connection", "getaddrinfo",
                                  "network", "ssl", "proxy", "resolve",
                                  "cannot connect", "no route")):
            hint = (
                "\n提示：edge-tts 需访问微软在线服务，请确认已设置外网代理：\n"
                "  export https_proxy=http://host:port http_proxy=http://host:port"
            )
        _die(f"edge-tts 合成失败（退出码 {proc.returncode}）:\n{err}{hint}", code=4)

    if not media_out.is_file() or media_out.stat().st_size == 0:
        _die(
            "edge-tts 未产出有效音频（文件缺失或为空）。"
            "常见原因：网络/代理未通，或音色名无效（用 `voices` 查看）。",
            code=4,
        )


def _transcode(src: Path, dst: Path, fmt: str) -> None:
    """用 ffmpeg 把音频转成目标格式。"""
    if not _has_ffmpeg():
        _die(f"--format {fmt} 需要 ffmpeg 转码，但未找到 ffmpeg。", code=3)
    muxer = "ipod" if fmt == "m4a" else fmt
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(src), "-f", muxer, str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        _die(f"ffmpeg 转码失败:\n{proc.stderr.strip()}", code=4)


# ── 闭源口播（好嗓子，优先）────────────────────────────────────────
# tts-voiceover 及所有用它的视频 SKILL(auto-short-video/paper-explainer…)的旁白，配了 VOICE_PROVIDER
# 就默认走闭源云 TTS。auto 仅在确认未提交且用户允许时可切换 Edge。

class ClosedTTSError(Exception):
    """闭源 TTS 合成失败。"""


def _closed_provider() -> str | None:
    p = (os.environ.get("VOICE_PROVIDER") or "").strip()
    return p or None


def _closed_voice_id(voice: str | None) -> str | None:
    """优先使用显式音色 ID，其次使用配置的默认旁白音色或服务商默认值。"""
    if voice is not None:
        return voice
    vid = (os.environ.get("VOICE_NARRATOR_VOICE_ID") or "").strip()
    if vid:
        return vid
    if _closed_provider() == "openai-compatible":
        model = (os.environ.get("VOICE_MODEL") or "").strip() or "FunAudioLLM/CosyVoice2-0.5B"
        return f"{model}:alex"
    return None


def _split_sentences(text: str) -> list[str]:
    """按中英文句末标点/换行切句（用于逐句闭源合成 + 生成分句 SRT）。"""
    import re
    parts = re.split(r"(?<=[。！？!?；;\n])|(?<=[a-z]\.)\s+(?=[A-Z])", text)
    return [s.strip() for s in parts if s and s.strip()]


def _srt_ts(sec: float) -> str:
    if sec < 0:
        sec = 0.0
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _concat_mp3(parts: list[Path], out: Path) -> None:
    """拼接多个 mp3 到 out。单个直接复制；多个用 ffmpeg concat。"""
    if len(parts) == 1:
        shutil.copyfile(parts[0], out)
        return
    if not _has_ffmpeg():
        _die("闭源逐句合成后需 ffmpeg 拼接，但未找到 ffmpeg。", code=3)
    with tempfile.TemporaryDirectory() as d:
        lst = Path(d) / "list.txt"
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-f", "mp3", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:  # -c copy 偶尔因编码不一致失败 → 重编码兜底
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                   "-f", "concat", "-safe", "0", "-i", str(lst), "-c:a", "libmp3lame", "-f", "mp3", str(out)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                _die(f"ffmpeg 拼接失败:\n{proc.stderr.strip()}", code=4)


def _run_closed(text: str, out: Path, fmt: str, subtitle: Path | None, voice: str | None) -> None:
    """闭源云 TTS 口播：按句 voice_clone 合成 → 拼接 → 按各句真实时长写分句 SRT。失败抛 ClosedTTSError。"""
    provider = _closed_provider()
    if not provider:
        raise ClosedTTSError("未配置 VOICE_PROVIDER")
    vc = Path(__file__).resolve().parent / "voice_clone.py"
    vid = _closed_voice_id(voice)
    sents = _split_sentences(text) or [text.strip()]
    with tempfile.TemporaryDirectory() as d:
        parts: list[Path] = []
        for i, s in enumerate(sents):
            pm = Path(d) / f"p{i:03d}.mp3"
            def synthesize(target):
                cmd = [sys.executable, str(vc), "clone", "--provider", provider,
                       "--text", s, "-o", str(target)]
                if vid:
                    cmd += ["--voice-id", vid]
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode != 0 or not target.is_file() or not target.stat().st_size:
                    detail = (r.stderr or r.stdout or "voice_clone 无输出").strip()[-300:]
                    if r.returncode == recovery.NOT_SUBMITTED:
                        raise recovery.Unsubmitted(detail)
                    raise ClosedTTSError(f"第 {i+1} 句待核实：{detail}")
            try:
                recovery.audio("narration", provider, [str(out), s, vid], pm, synthesize)
            except recovery.Unsubmitted as exc:
                if parts:
                    raise ClosedTTSError(f"前 {i} 句已保留。{exc}") from exc
                raise
            parts.append(pm)
        target_mp3 = Path(d) / "joined.mp3"
        _concat_mp3(parts, target_mp3)
        staged = target_mp3
        if fmt != "mp3":
            staged = Path(d) / f"joined.{fmt}"
            _transcode(target_mp3, staged, fmt)
        recovery.validate_audio(staged)
        if subtitle:
            lines_srt, t = [], 0.0
            for i, (s, pm) in enumerate(zip(sents, parts), 1):
                dur = _probe_duration(pm)
                if dur <= 0:  # 无 ffprobe → 按字数粗估（中文约 4.5 字/秒）
                    dur = max(1.0, len(s) / 4.5)
                lines_srt.append(f"{i}\n{_srt_ts(t)} --> {_srt_ts(t + dur)}\n{s}\n")
                t += dur
            with recovery.atomic_output(subtitle) as target:
                target.write_text("\n".join(lines_srt), encoding="utf-8")
        with recovery.atomic_output(out) as target:
            shutil.copyfile(staged, target)


def _run_local(text: str, out: Path, fmt: str, subtitle: Path | None, voice: str, args) -> None:
    """Synthesize with the installed macOS voice without a network fallback."""
    if sys.platform != 'darwin' or not Path('/usr/bin/say').is_file():
        _die('本机配音需要 macOS 系统语音和已安装音色；未调用在线服务。', code=3)
    if any((args.rate, args.volume, args.pitch, args.proxy)):
        _die('本机配音使用系统默认语速、音量和音调，请去掉这些调节参数及代理。', code=2)
    try:
        available = subprocess.run(['/usr/bin/say', '-v', '?'], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        _die('本机音色目录读取超时，请待语音服务空闲后重试。未调用在线服务。', code=4)
    voices = [line.partition('#')[0].rsplit(maxsplit=1) for line in available.stdout.splitlines()]
    if available.returncode or not any(len(entry) == 2 and entry[0].strip() == voice for entry in voices):
        _die('未找到指定的本机音色，请先在系统语音设置中确认。未调用在线服务。', code=3)
    sentences = _split_sentences(text) if subtitle else [text]
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.tts-') as directory:
        work = Path(directory)
        wave_path, segment = work / 'joined.wav', work / 'segment.wav'
        transcript = work / 'sentence.txt'
        cues = []
        total_frames = 0
        sample_rate = 22050
        with wave.open(str(wave_path), 'wb') as merged:
            merged.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
            for index, sentence in enumerate(sentences, 1):
                transcript.write_text(sentence, encoding='utf-8')
                segment.unlink(missing_ok=True)
                result = subprocess.run(['/usr/bin/say', '-v', voice, '--file-format=WAVE',
                                         '--data-format=LEI16@22050', '-f', str(transcript), '-o', str(segment)],
                                        capture_output=True, timeout=90)
                if result.returncode or not segment.is_file():
                    _die('本机音色无法合成，请确认系统语音设置中已安装该音色。未调用在线服务。', code=4)
                with wave.open(str(segment), 'rb') as audio:
                    start, frames = total_frames, audio.getnframes()
                    if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, sample_rate) or not frames:
                        _die('系统语音未生成可用的音频，未调用在线服务。', code=4)
                    merged.writeframesraw(audio.readframes(frames))
                    total_frames += frames
                cues.append(f'{index}\n{_srt_ts(start / sample_rate)} --> {_srt_ts(total_frames / sample_rate)}\n{sentence}')
        staged = wave_path
        if fmt != 'wav':
            staged = work / f'joined.{fmt}'
            _transcode(wave_path, staged, fmt)
        if subtitle:
            subtitle.write_text('\n\n'.join(cues) + '\n', encoding='utf-8')
        os.replace(staged, out)


# ── 子命令 ──────────────────────────────────────────────────────────
def cmd_speak(args) -> int:
    text = _read_text(args)
    out = Path(args.output).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    fmt = args.format
    if fmt == "auto":
        fmt = out.suffix.lstrip(".").lower() or "mp3"
    if fmt not in ("mp3", "wav", "m4a"):
        _die(f"不支持的输出格式: {fmt}（支持 mp3/wav/m4a）", code=2)

    subtitle = Path(args.subtitle).expanduser().resolve() if args.subtitle else None
    if args.file:
        source = Path(args.file).expanduser()
        if any(path and path.exists() and source.samefile(path) for path in (out, subtitle)):
            _die("配音和字幕不能覆盖输入文稿，请另选输出路径。", code=2)
    if subtitle:
        if subtitle == out or (subtitle.exists() and out.exists() and subtitle.samefile(out)):
            _die("音频和字幕必须写入不同的文件", code=2)
        subtitle.parent.mkdir(parents=True, exist_ok=True)

    engine = getattr(args, "engine", "auto")
    voice = args.voice
    if voice is not None and not voice.strip():
        _die("--voice 需要音色名称或 ID", code=2)
    if engine == "local":
        voice = "Tingting" if voice is None or voice == DEFAULT_VOICE else voice
        try:
            _run_local(text, out, fmt, subtitle, voice, args)
        except (OSError, EOFError, wave.Error, subprocess.TimeoutExpired):
            _die('本机语音未能完成，请检查已安装音色和保存位置后重试。未调用在线服务。', code=4)
        print(f"✅ {out}（本机系统语音 {voice}）")
        if subtitle:
            print(f"✅ 字幕 {subtitle}")
        return 0
    # 保留 Edge 音色名，只有在确认未提交时才能按显式选择启用。
    strict_cloud_voice = engine == "auto" and voice is not None and not EDGE_VOICE_NAME.fullmatch(voice)
    use_closed = engine == "closed" or (engine == "auto" and (_closed_provider() or strict_cloud_voice))
    if engine == "auto" and not strict_cloud_voice:
        # Configuration changes between invocations must not redirect a pending request.
        try:
            route = _closed_provider() or "edge"
            selection = [str(out), text, voice]
            allow_edge = getattr(args, "allow_edge", False)
            default = _closed_voice_id(None) if use_closed else None
            use_closed = recovery.automatic_route(selection, route, default, allow_edge=allow_edge) != "edge"
        except recovery.SpeechError as exc:
            _die(str(exc), 4)
    if use_closed:
        try:
            closed_voice = voice if engine == "closed" or strict_cloud_voice else None
            _run_closed(text, out, fmt, subtitle, closed_voice)
            dur = _probe_duration(out)
            dur_str = f"{dur:.1f}s" if dur >= 0 else "时长未知(无 ffprobe)"
            print(f"✅ {out}  ({out.stat().st_size/1024:.0f} KB, {dur_str}, 闭源 {_closed_provider()})")
            if subtitle:
                print(f"✅ 字幕 {subtitle}")
            return 0
        except recovery.Unsubmitted as exc:
            if engine != "auto" or strict_cloud_voice or not getattr(args, "allow_edge", False):
                _die(f"闭源配音未提交：{exc}", 4)
            try:
                recovery.automatic_route(selection, route, default, allow_edge=True, fallback=True)
            except recovery.SpeechError as error:
                _die(str(error), 4)
            print("云配音未提交，按 --allow-edge 选择 Edge。", file=sys.stderr)
        except (ClosedTTSError, recovery.SpeechError, OSError) as exc:
            _die(f"闭源配音失败：{exc}。已保留成功音轨，请核对原服务记录。", 4)

    voice = voice or DEFAULT_VOICE
    def edge(target, captions=None):
        _run_edge_tts(text, target, voice=voice, rate=args.rate, volume=args.volume,
                      pitch=args.pitch, subtitle=captions, proxy=args.proxy)
    try:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            raw = work / "speech.mp3"
            captions = work / "speech.srt" if subtitle else None
            recovery.audio("edge", "edge", [str(out), text, voice, args.rate, args.volume,
                                             args.pitch, bool(subtitle)], raw, edge, subtitle=captions)
            with recovery.atomic_output(out) as target:
                if fmt == "mp3":
                    shutil.copyfile(raw, target)
                else:
                    _transcode(raw, target, fmt)
                    recovery.validate_audio(target, fmt)
            if subtitle:
                with recovery.atomic_output(subtitle) as target:
                    shutil.copyfile(captions, target)
    except (recovery.SpeechError, OSError) as exc:
        _die(str(exc), 4)

    recovery.acknowledge_line(out, "edge")
    dur = _probe_duration(out)
    kb = out.stat().st_size / 1024
    dur_str = f"{dur:.1f}s" if dur >= 0 else "时长未知(无 ffprobe)"
    print(f"✅ {out}  ({kb:.0f} KB, {dur_str}, 音色 {voice})")
    if subtitle:
        print(f"✅ 字幕 {subtitle}")
    return 0


def cmd_voices(args) -> int:
    """列出常用中文音色。默认用内置精选表，--all 走 edge-tts 拉全量 zh-。"""
    if args.all:
        binp = _edge_tts_bin()
        cmd = [binp, "--list-voices"]
        proxy = args.proxy or _env_proxy()
        if proxy:
            cmd += ["--proxy", proxy]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            _die(
                "edge-tts --list-voices 失败（可能网络/代理未通）:\n"
                + (proc.stderr or proc.stdout or "").strip(),
                code=4,
            )
        printed = False
        for line in proc.stdout.splitlines():
            if line.startswith("zh-") or line.startswith("Name") or not line.strip():
                print(line)
                printed = True
        if not printed:
            print(proc.stdout)
        return 0

    print("常用中文音色（--voice 传左侧名称；--all 查看全量 zh- 音色）：\n")
    for name, desc in COMMON_ZH_VOICES:
        mark = "  ← 默认" if name == DEFAULT_VOICE else ""
        print(f"  {name:<34} {desc}{mark}")
    print("\n语速/音量/音调示例：--rate +10% / --volume +20% / --pitch +2Hz")
    return 0


# ── 自检 ────────────────────────────────────────────────────────────
def cmd_selftest(engine: str = "edge") -> int:
    if engine == "edge":
        _edge_tts_bin()
    if engine == "edge" and not _env_proxy():
        print(
            "[selftest] 警告：未检测到 http(s)_proxy 环境变量，"
            "edge-tts 需外网，可能失败。", file=sys.stderr,
        )
    print("[selftest] 合成一句中文「配音测试，你好」…")
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "selftest.mp3"
        ns = argparse.Namespace(
            text="配音测试，你好", file=None, output=str(out),
            voice=DEFAULT_VOICE, rate=None, volume=None, pitch=None,
            subtitle=None, proxy=None, format="mp3", engine=engine,
        )
        cmd_speak(ns)
        if not out.is_file() or out.stat().st_size == 0:
            _die("selftest 失败：未产出 mp3 或文件为空", code=1)
        dur = _probe_duration(out)
        if shutil.which("ffprobe") is not None:
            if dur <= 0:
                _die(f"selftest 失败：ffprobe 探测时长非正 ({dur})", code=1)
            print(f"[selftest] mp3 时长 {dur:.2f}s（ffprobe 确认 > 0）")
        else:
            print("[selftest] 无 ffprobe，跳过时长断言（文件已确认 > 0 字节）")
    print(f"[PASS] selftest 通过，{engine} 引擎已合成 mp3")
    return 0


# ── argparse ────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="tts.py",
        description="文字转语音（TTS）配音：edge-tts 的确定性封装（子命令）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--selftest", action="store_true",
                    help="合成一句中文并校验 mp3")
    ap.add_argument("--selftest-engine", choices=["local", "edge"],
                    help="自检引擎，默认 edge。macOS 离线自检选 local")
    sub = ap.add_subparsers(dest="cmd", metavar="<子命令>")

    p = sub.add_parser("speak", help="合成语音：--text/--file → --output")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("-t", "--text", help="要合成的文本")
    g.add_argument("-f", "--file", help="从文本文件读取内容（长文本推荐）")
    p.add_argument("-o", "--output", required=True,
                   help="输出音频路径")
    p.add_argument("-v", "--voice",
                   help="音色名称或 ID（指定云端音色用 --engine closed --voice ID）")
    p.add_argument("--engine", choices=["auto", "closed", "edge", "local"], default="auto",
                   help="配音引擎：local=仅用已安装的 macOS 系统语音；auto/closed/edge 使用在线服务")
    p.add_argument("--allow-edge", action="store_true",
                   help="仅限 auto 且首句确认未提交时允许转交微软 Edge；未知结果始终停止")
    p.add_argument("--rate", help="语速，如 +10%% / -20%%")
    p.add_argument("--volume", help="音量，如 +20%% / -10%%")
    p.add_argument("--pitch", help="音调，如 +2Hz / -5Hz")
    p.add_argument("--subtitle", help="同时输出 SRT 字幕到此路径")
    p.add_argument("--format", choices=["auto", "mp3", "wav", "m4a"],
                   default="auto",
                   help="输出格式（auto 按扩展名推断，无扩展名时使用 mp3）")
    p.add_argument("--proxy", help="外网代理（默认读 https_proxy/http_proxy 环境变量）")
    p.set_defaults(func=cmd_speak)

    p = sub.add_parser("voices", help="列出常用中文音色")
    p.add_argument("--all", action="store_true",
                   help="调 edge-tts 拉取全量 zh- 音色（需外网）")
    p.add_argument("--proxy", help="外网代理（默认读环境变量）")
    p.set_defaults(func=cmd_voices)

    return ap


def main(argv: list[str] | None = None) -> int:
    # 加载 .env（VOICE_PROVIDER/VOICE_API_KEY 等常只写在 .env）——否则 auto 看不到闭源配置、误退 edge。
    try:
        import ai_video
        ai_video.load_env_file(ai_video.find_default_env_file())
    except Exception:  # noqa: BLE001
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.selftest_engine and not args.selftest:
        ap.error("--selftest-engine 需要与 --selftest 一起使用")
    if args.selftest:
        return cmd_selftest(args.selftest_engine or "edge")
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
