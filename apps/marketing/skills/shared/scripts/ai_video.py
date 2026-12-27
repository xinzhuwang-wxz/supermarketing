#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""AI 视频生成（文生视频 / 图生视频 / 数字人口播），多 provider 可插拔。

用户自备 API key（视频生成 API 均为异步：提交任务 → 轮询 → 下载结果）。
配置来自环境变量或 .env（脚本从营销项目根目录读取 .env）。

Provider（--provider 或 env VIDEO_PROVIDER）：
  dashscope          阿里通义万相视频（Wan）。env DASHSCOPE_API_KEY
  ark                火山引擎 ARK（Seedance）。env ARK_API_KEY
  kling              快手可灵。env KLING_ACCESS_KEY / KLING_SECRET_KEY（JWT 鉴权）
  openai-compatible  通用 /videos 端点。env VIDEO_API_KEY / VIDEO_BASE_URL / VIDEO_MODEL
  xhs-maas           小红书内网 MaaS（happyhorse 文/图生视频）。env XHS_MAAS_API_KEY
                     （须配置 XHS_MAAS_VIDEO_BASE，可选 XHS_MAAS_T2V_MODEL / XHS_MAAS_I2V_MODEL /
                     XHS_MAAS_RESOLUTION）。DashScope 风格异步 + api-key 头，内网直连（绕代理）。
  agnes              Agnes（apihub.agnes-ai.com，agnes-video-2.5-flash）。env AGNES_API_KEY
                     （可选 AGNES_BASE_URL / AGNES_MODEL / AGNES_SIZE）。OpenAI Videos 兼容创建
                     POST /v1/videos + 自定义端点 GET /agnesapi 轮询；默认带原生音频；外网走代理。

子命令：
  text2video    文生视频：--prompt [--duration --ratio --model -o]
  image2video   图生视频（含数字人首帧驱动）：--image --prompt [...]
  check         离线校验当前 provider 所需 env（不发请求）

说明：各 provider 的请求/响应 schema 依据其公开 REST 文档实现，端点/字段各版本略有差异，
model / base_url 均可用 env 覆盖；如报错请对照最新官方文档调整。
"""
from __future__ import annotations

import argparse
import base64
from contextlib import ExitStack
import difflib
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
from output_paths import OUTPUTS_DIR, validate_output_path
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from artifact_checkpoints import CheckpointError, atomic_output
from model_registry import VIDEO_CAPABILITY_KEYS as CAP_KEYS, env_aliases, provider_ids, provider_required_env

try:
    # Windows 非交互式/管道 stdout 默认落到系统 ANSI 代码页（如 cp1252），打印中文
    # 提示（必填/可选/缺失……）会抛 UnicodeEncodeError 而不是正常退出。
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

UA = "Easel-ai-video/0.1"

DEFAULT_DASHSCOPE_BASE = "https://dashscope.aliyuncs.com/api/v1"
DEFAULT_DASHSCOPE_MODEL = "wan2.1-t2v-turbo"
DEFAULT_ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_ARK_MODEL = "doubao-seedance-1-0-lite-t2v"
DEFAULT_KLING_BASE = "https://api.klingai.com"
# 小红书内网 MaaS（happyhorse 文/图生视频，DashScope 风格异步 + api-key 头，需直连）
# Agnes（apihub.agnes-ai.com）：OpenAI Videos 兼容创建 + 自定义端点轮询（外网，走代理）
DEFAULT_AGNES_BASE = "https://apihub.agnes-ai.com/v1"
DEFAULT_AGNES_POLL_BASE = "https://apihub.agnes-ai.com/agnesapi"
DEFAULT_AGNES_MODEL = "agnes-video-2.5-flash"

# 内网/OSS 直连 opener（绕过环境代理）——外网代理常挡内网 MaaS 与 aliyuncs OSS
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ENV_ALIASES = env_aliases("video")


# ── 基础工具 ──────────────────────────────────────────────

def _require_outputs() -> None:
    if os.environ.get("EASEL_ROOT"):
        from easel.media_tasks import RestoredOutputsUnavailable, require_configured_outputs

        try:
            require_configured_outputs()
        except RestoredOutputsUnavailable as exc:
            fail(str(exc))


def fail(message: str, exit_code: int = 1) -> "None":
    print(f"错误：{message}", file=sys.stderr)
    sys.exit(exit_code)


def strip_env_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def find_default_env_file() -> Path | None:
    project = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[3])
    env_file = project / ".env"
    return env_file if env_file.is_file() else None


def load_env_file(env_file: Path | None) -> None:
    if env_file is None:
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        print(f"警告：无法读取 .env 文件：{exc}", file=sys.stderr)
        return
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            print(f"警告：.env 第 {line_number} 行不是 KEY=value，已跳过。", file=sys.stderr)
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            print(f"警告：.env 第 {line_number} 行缺少变量名，已跳过。", file=sys.stderr)
            continue
        if key not in os.environ:
            os.environ[key] = strip_env_value(value)


def env_lookup(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    for alias in ENV_ALIASES.get(name, ()):
        val = os.environ.get(alias, "").strip()
        if val:
            return val
    return ""


def require_env(name: str) -> str:
    val = env_lookup(name)
    if not val:
        aliases = ENV_ALIASES.get(name, ())
        hint = f"（别名：{ '、'.join(aliases) }）" if aliases else ""
        fail(f"未配置 {name}{hint}，请在 .env 或环境变量中填入你的 API key。")
    return val


PROVIDERS = provider_ids("video")

# Provider 能力只负责请求映射；最终是否真的产出可用音频必须以 ffprobe/ASR 审计为准。
# native_audio=能否生成原生同步音频；dialogue=能否按 prompt 尝试生成画内对白；
# dialogue_faithful=能否**逐字忠实**生成我们指定的台词（默认 False，保守——多数模型做不到，
#   需 `probe-dialogue` 真机探针或 VIDEO_CAPABILITIES_JSON 确认后才置 True）。
# 短剧会区分未实测默认与探针结论：未实测仍 native-first，探针确认不忠实才预留口型后配音。
PROVIDER_CAPABILITIES: dict[str, dict[str, Any]] = {
    "dashscope": {"native_audio": False, "dialogue": False, "dialogue_faithful": False, "audio_reference": False},
    "ark": {"native_audio": True, "dialogue": True, "dialogue_faithful": False, "audio_reference": False,
            "audio_field": "generate_audio", "audio_location": "root"},
    "kling": {"native_audio": False, "dialogue": False, "dialogue_faithful": False, "audio_reference": False},
    "openai-compatible": {"native_audio": False, "dialogue": False, "dialogue_faithful": False, "audio_reference": False},
    "xhs-maas": {"native_audio": True, "dialogue": True, "dialogue_faithful": False, "audio_reference": False,
                 "audio_default": True},
    # agnes-video-2.5-flash：实测默认生成原生音频（prompt 描述声音，无开关字段）；reference 模式可传 audios。
    # dialogue 忠实度未测 → 保守 False，需 probe-dialogue 或 VIDEO_CAPABILITIES_JSON 确认后再置 True。
    "agnes": {"native_audio": True, "dialogue": False, "dialogue_faithful": False,
              "audio_reference": True, "audio_default": True},
}

# probe-dialogue 真机探针结论缓存（默认 < 缓存 < VIDEO_CAPABILITIES_JSON）
PROBE_CACHE_PATH = Path.home() / ".easel-video-capabilities.json"


def _probe_cache_path() -> Path:
    """DSH keeps capability observations inside its configured product workspace."""
    override = os.environ.get("VIDEO_CAPABILITIES_CACHE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    root = os.environ.get("SUPERMARKETING_ROOT", "").strip()
    if not root and os.environ.get("EASEL_AGENT_RUNTIME", "").strip().lower() == "dsh":
        root = os.environ.get("EASEL_ROOT", "").strip()
    if root:
        return Path(root).resolve() / "outputs" / "_cache" / "video-capabilities.json"
    return PROBE_CACHE_PATH


def _load_probe_cache() -> dict:
    """读探针缓存 {"provider:model": {"dialogue_faithful": bool, "probe": {...}}}；无/损坏返回空。"""
    try:
        data = json.loads(_probe_cache_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_probe_cache(provider: str, model: str | None, entry: dict) -> None:
    """把某 provider:model 的探针结论并入缓存（原子写）。"""
    cache = _load_probe_cache()
    cache[f"{provider}:{model or ''}"] = entry
    destination = _probe_cache_path()
    tmp = destination.with_suffix(".json.tmp")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, destination)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def provider_capabilities(provider: str, model: str | None = None) -> dict[str, Any]:
    """返回统一能力协议；VIDEO_CAPABILITIES_JSON 可覆盖任意新 provider/model 网关差异。"""
    cap = {"provider": provider, "model": model, **PROVIDER_CAPABILITIES[provider]}
    # 优先级：内置默认 < 探针缓存 < VIDEO_CAPABILITIES_JSON（env 覆盖最高＝「配置可覆盖」）
    cache = _load_probe_cache()
    for key in (provider, f"{provider}:{model or ''}"):
        if isinstance(cache.get(key), dict):
            cap.update({k: v for k, v in cache[key].items() if k in CAP_KEYS})
    raw = os.environ.get("VIDEO_CAPABILITIES_JSON", "").strip()
    if raw:
        try:
            override = json.loads(raw)
        except json.JSONDecodeError as exc:
            fail(f"VIDEO_CAPABILITIES_JSON 不是有效 JSON：{exc}")
        if not isinstance(override, dict):
            fail("VIDEO_CAPABILITIES_JSON 顶层必须是对象")
        # 支持 {"native_audio":true} 或 {"ark": {...}, "ark:model": {...}}。
        if CAP_KEYS & override.keys():
            cap.update({k: v for k, v in override.items() if k in CAP_KEYS})
        for key in (provider, f"{provider}:{model}" if model else None):
            if key and isinstance(override.get(key), dict):
                cap.update(override[key])
    return cap


def dialogue_faithful_source(provider: str, model: str | None = None) -> str:
    """`dialogue_faithful` 的判定来源：'env'（VIDEO_CAPABILITIES_JSON 显式声明）|
    'probe'（probe-dialogue 探针缓存）| 'default'（**从未实测**的保守默认）。
    用于让上游区分「实测过的 false」和「没测过、默认 false」，避免跳过探针直接采用默认。"""
    raw = os.environ.get("VIDEO_CAPABILITIES_JSON", "").strip()
    if raw:
        try:
            override = json.loads(raw)
        except json.JSONDecodeError:
            override = None
        if isinstance(override, dict):
            if "dialogue_faithful" in override:
                return "env"
            for key in (provider, f"{provider}:{model}" if model else None):
                if key and isinstance(override.get(key), dict) and "dialogue_faithful" in override[key]:
                    return "env"
    cache = _load_probe_cache()
    for key in (provider, f"{provider}:{model or ''}"):
        if isinstance(cache.get(key), dict) and "dialogue_faithful" in cache[key]:
            return "probe"
    return "default"


def _audio_value(args: argparse.Namespace, provider: str, model: str | None) -> bool | None:
    """None=不向不支持/未知的接口乱塞字段；bool=显式映射 provider 音频开关。"""
    mode = getattr(args, "audio", "auto")
    cap = provider_capabilities(provider, model)
    if mode == "on" and not cap.get("native_audio"):
        fail(f"{provider} / {model or '默认模型'} 未声明原生音频能力；"
             "请切换模型或用 VIDEO_CAPABILITIES_JSON 登记其请求字段，不能盲传参数。")
    if not cap.get("native_audio"):
        return None
    return mode != "off"


def _put_audio(payload: dict[str, Any], params: dict[str, Any] | None,
               args: argparse.Namespace, provider: str, model: str | None) -> None:
    value = _audio_value(args, provider, model)
    if value is None:
        return
    cap = provider_capabilities(provider, model)
    field = cap.get("audio_field")
    if not field:
        if getattr(args, "audio", "auto") == "off":
            fail(f"{provider} 已知会默认生成原生音频，但未登记关闭音频的请求字段；"
                 "请用 VIDEO_CAPABILITIES_JSON 补充 audio_field/audio_location。")
        return
    field = str(field)
    if cap.get("audio_location") == "parameters":
        if params is None:
            fail(f"{provider} 音频能力配置要求 parameters，但该适配器没有 parameters")
        params[field] = value
    else:
        payload[field] = value


def resolve_provider(explicit: str | None) -> str:
    provider = (explicit or os.environ.get("VIDEO_PROVIDER", "") or "").strip()
    if not provider:
        fail("未指定 provider。请用 --provider 或设置 env VIDEO_PROVIDER。"
             f"可选：{ '、'.join(PROVIDERS) }。")
    if provider not in PROVIDERS:
        fail(f"不支持的 provider：{provider}。可选：{ '、'.join(PROVIDERS) }。")
    return provider


def resolve_model(provider: str, explicit: str | None = None, *, image: bool = False) -> str:
    """Resolve the effective model exactly as the provider adapter will use it."""
    if explicit and explicit.strip():
        return explicit.strip()
    env_names = {
        "dashscope": ("DASHSCOPE_VIDEO_MODEL",),
        "ark": ("ARK_MODEL",),
        "openai-compatible": ("VIDEO_MODEL",),
        "xhs-maas": (("XHS_MAAS_I2V_MODEL",) if image else ("XHS_MAAS_T2V_MODEL",)),
        "agnes": ("AGNES_MODEL",),
    }.get(provider, ())
    for name in env_names:
        value = env_lookup(name)
        if value:
            return value
    defaults = {
        "dashscope": DEFAULT_DASHSCOPE_MODEL,
        "ark": DEFAULT_ARK_MODEL,
        "openai-compatible": "sora-1",
        "xhs-maas": "happyhorse-1.0-i2v" if image else "happyhorse-1.0-t2v",
        "agnes": DEFAULT_AGNES_MODEL,
    }
    return defaults.get(provider, "")


# ── HTTP ──────────────────────────────────────────────────

def http_request(url: str, headers: dict[str, str], method: str = "GET",
                 payload: dict[str, Any] | None = None, timeout: int = 60,
                 direct: bool = False) -> dict[str, Any]:
    base_headers = {"User-Agent": UA}
    base_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        base_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=base_headers, method=method)
    open_fn = _NO_PROXY_OPENER.open if direct else urllib.request.urlopen
    if method == "POST":
        _require_outputs()
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        fail(f"接口返回 HTTP {exc.code}：{detail[:500]}")
    except urllib.error.URLError as exc:
        fail(f"无法连接接口：{exc.reason}")
    except (http.client.RemoteDisconnected, TimeoutError):
        fail("接口连接失败或超时，请核实原任务和计费。")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"接口返回的不是有效 JSON：{raw[:500]}")
    if not isinstance(parsed, dict):
        fail("接口返回格式不正确：顶层不是对象。")
    return parsed


def require_video_decoder() -> str:
    decoder = shutil.which("ffmpeg")
    if not decoder:
        fail("本机缺少 FFmpeg，无法验证视频交付。")
    return decoder


def verify_downloaded_video(decoder: str, path: Path) -> None:
    result = subprocess.run(
        [decoder, "-v", "error", "-xerror", "-err_detect", "explode",
         "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi,mpeg,mpegts",
         "-i", str(path), "-map", "0:V:0", "-map", "0:a?", "-progress", "pipe:1",
         "-nostats", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    frames = [line.partition("=")[2].strip() for line in result.stdout.splitlines()
              if line.startswith("frame=")]
    if result.returncode or result.stderr.strip() or not frames or not frames[-1].isdigit() or int(frames[-1]) < 1:
        fail("下载结果无法完整解码为视频，已保留已有产物。")


def download_video(url: str, output: Path, timeout: int = 300, direct: bool = False, *, overwrite: bool = True) -> Path:
    decoder = require_video_decoder()
    if not output.suffix:
        suffix = Path(urllib.parse.urlparse(url).path).suffix or ".mp4"
        output = output.with_suffix(suffix)
    print("  下载原任务视频并校验…", file=sys.stderr)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    open_fn = _NO_PROXY_OPENER.open if direct else urllib.request.urlopen
    _require_outputs()
    try:
        with atomic_output(output, overwrite=overwrite) as staged:
            with open_fn(req, timeout=timeout) as resp:
                if getattr(resp, "status", None) == 206 or resp.headers.get("Content-Range") is not None:
                    fail("供应方只返回了部分视频，已保留已有产物。")
                length = resp.headers.get("Content-Length")
                _require_outputs()
                with staged.open("wb") as destination:
                    shutil.copyfileobj(resp, destination)
                if length is not None and (
                    not length.isdecimal() or staged.stat().st_size != int(length)
                ):
                    fail("供应方视频字节数与响应不符，已保留已有产物。")
            verify_downloaded_video(decoder, staged)
            _require_outputs()
    except http.client.IncompleteRead:
        fail("视频下载中断，已保留已有产物。")
    except (TimeoutError, subprocess.TimeoutExpired):
        fail("视频下载或校验超时，已保留已有产物。")
    except FileExistsError:
        fail("原产物位置已有文件，已保留现有产物。")
    except (OSError, CheckpointError):
        fail("无法完成视频下载，已保留已有产物。")
    return output


def _find_video_url(obj: Any) -> str | None:
    keys = ("video_url", "video", "url", "file_url", "output_url", "videoUrl")
    if isinstance(obj, dict):
        for key in keys:
            val = obj.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val
        for val in obj.values():
            found = _find_video_url(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_video_url(item)
            if found:
                return found
    elif isinstance(obj, str):
        if obj.startswith("http") and obj.lower().split("?")[0].endswith((".mp4", ".mov", ".webm")):
            return obj
    return None


def _image_to_data_or_url(image: str) -> str:
    """输入图：http(s) 直接用 URL；本地文件转 base64 data URI。"""
    if image.startswith("http"):
        return image
    p = Path(image)
    if not p.is_file():
        fail(f"输入图片不存在：{image}")
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _poll(task_url: str, headers: dict[str, str], interval: int, timeout: int,
          status_path: tuple[str, ...] = ("output", "task_status"),
          done=("SUCCEEDED", "SUCCESS", "COMPLETED"),
          bad=("FAILED", "CANCELED", "ERROR", "UNKNOWN"),
          payload: dict[str, Any] | None = None, direct: bool = False,
          expected_id: str | int | None = None, agnes: bool = False) -> dict[str, Any]:
    start = time.time()
    while True:
        elapsed = time.time() - start
        if elapsed > timeout:
            fail(f"任务超时（{timeout}s），可稍后用 task_id 手动查询。")
        result = http_request(task_url, headers, method="GET", payload=payload, direct=direct)
        if expected_id is not None:
            fields = ("id", "task_id", "video_id") if agnes else ("id", "task_id")
            if len(status_path) > 1:
                fields = ("task_id",)
                identity = result.get(status_path[0], {})
            elif not any(k in result for k in fields) and isinstance(result.get("data"), dict):
                identity = result["data"]
            else:
                identity = result
            if (not isinstance(identity, dict)
                    or any(k in identity and str(identity[k]) != str(expected_id) for k in fields)
                    or "task_id" in result and str(result["task_id"]) != str(expected_id)):
                fail("状态响应与原视频任务 ID 不一致。")
        node: Any = result
        for k in status_path:
            node = node.get(k, {}) if isinstance(node, dict) else {}
        status = str(node).upper() if isinstance(node, str) else ""
        if status in done:
            return result
        if status in bad:
            fail(f"任务失败：状态={status}，{json.dumps(result)[:300]}")
        print(f"  轮询中... 状态={status or '?'} 耗时={elapsed:.0f}s", file=sys.stderr)
        time.sleep(interval)


def _media_tasks():
    try:
        import easel.media_tasks as media_tasks
    except ModuleNotFoundError as exc:
        if exc.name != "easel" or os.environ.get("SUPERMARKETING_MEDIA_TASK_ID") is not None:
            raise
        return None
    return media_tasks


def _submit_video(args, provider, configuration, endpoint, headers, payload, **kwargs):
    args.media_task_record_id = None
    args.media_submission = None
    if os.environ.get("EASEL_ROOT"):
        from easel.media_tasks import begin_submission
        try:
            args.media_submission = begin_submission("video", args.output, provider, configuration, payload)
        except ValueError as exc:
            fail(str(exc))
        if args.media_submission and args.media_submission.recovered:
            return args.media_submission.recovered[0]
    return http_request(endpoint, headers, method="POST", payload=payload, **kwargs)


def _record_accepted(args: argparse.Namespace, provider: str, task_id: Any, image: str | None,
                     model: str, configuration: tuple[str, ...]) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", str(task_id)):
        fail("原视频任务编号无法验证，请核实原任务和计费。")
    media_tasks = _media_tasks()
    if media_tasks is None:
        return
    options = {"kind": "image2video" if image else "text2video", "model": model}
    try:
        stack = getattr(args, "media_task_stack", None)
        kwargs = {"generating": stack} if stack is not None else {}
        args.media_task_record_id = media_tasks.record_accepted(
            "video", str(task_id), args.output, provider, configuration, options, **kwargs)
        if args.media_submission:
            args.media_submission.accepted(args.media_task_record_id)
    except (OSError, ValueError):
        print(f"原任务 {task_id} 已受理，本机未能登记；请保留原任务 ID。", file=sys.stderr)


def _download_generated_video(url: str, args: argparse.Namespace, *, direct: bool = False) -> Path:
    output = download_video(url, Path(args.output), direct=direct)
    _finish_generation(getattr(args, "media_task_record_id", None), output)
    if getattr(args, "media_submission", None) and not args.media_task_record_id:
        try:
            args.media_submission.complete_sync([output])
        except (OSError, ValueError):
            fail("视频已保存但回执无法核对，请保留产物并核实计费。")
    return output


def _finish_generation(record_id: str | None, output: Path) -> None:
    if record_id:
        try:
            _media_tasks().finish_generation(record_id, [output])
        except ValueError as exc:
            fail(str(exc))


# ── provider: dashscope（通义万相 Wan）─────────────────────
def generate_dashscope(args: argparse.Namespace, image: str | None) -> Path:
    api_key = require_env("DASHSCOPE_API_KEY")
    base = (os.environ.get("DASHSCOPE_BASE_URL", "").strip() or DEFAULT_DASHSCOPE_BASE).rstrip("/")
    model = resolve_model("dashscope", args.model, image=image is not None)
    if image:
        endpoint = f"{base}/services/aigc/image2video/video-synthesis"
        input_block = {"img_url": _image_to_data_or_url(image), "prompt": args.prompt or ""}
    else:
        endpoint = f"{base}/services/aigc/text2video/video-synthesis"
        input_block = {"prompt": args.prompt}
    params: dict[str, Any] = {}
    if args.ratio:
        params["size"] = args.ratio.replace(":", "*")
    if args.duration:
        params["duration"] = args.duration
    payload = {"model": model, "input": input_block, "parameters": params}
    _put_audio(payload, params, args, "dashscope", model)
    headers = {"Authorization": f"Bearer {api_key}", "X-DashScope-Async": "enable"}
    print(f"[dashscope] 提交任务 {endpoint}（model={model}）...", file=sys.stderr)
    result = _submit_video(args, "dashscope", (base, api_key), endpoint, headers, payload)
    if isinstance(result, Path):
        return result
    task_id = (result.get("output") or {}).get("task_id")
    if not task_id:
        fail(f"提交失败：{result.get('message', json.dumps(result)[:300])}")
    _record_accepted(args, "dashscope", task_id, image, model, (base, api_key))
    print(f"[dashscope] 任务已提交：{task_id}", file=sys.stderr)
    task = _poll(f"{base}/tasks/{task_id}", {"Authorization": f"Bearer {api_key}"},
                 args.poll_interval, args.timeout, expected_id=task_id)
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task)[:300]}")
    return _download_generated_video(url, args)


# ── provider: ark（火山 Seedance）──────────────────────────
def generate_ark(args: argparse.Namespace, image: str | None) -> Path:
    api_key = require_env("ARK_API_KEY")
    base = (os.environ.get("ARK_BASE_URL", "").strip() or DEFAULT_ARK_BASE).rstrip("/")
    model = resolve_model("ark", args.model, image=image is not None)
    content: list[dict[str, Any]] = [{"type": "text", "text": args.prompt or ""}]
    if image:
        content.append({"type": "image_url", "image_url": {"url": _image_to_data_or_url(image)}})
    payload: dict[str, Any] = {"model": model, "content": content}
    if args.ratio:
        payload["ratio"] = args.ratio
    if args.duration:
        payload["duration"] = args.duration
    _put_audio(payload, None, args, "ark", model)
    headers = {"Authorization": f"Bearer {api_key}"}
    endpoint = f"{base}/contents/generations/tasks"
    print(f"[ark] 提交任务 {endpoint}（model={model}）...", file=sys.stderr)
    result = _submit_video(args, "ark", (base, api_key), endpoint, headers, payload)
    if isinstance(result, Path):
        return result
    task_id = result.get("id") or (result.get("data") or {}).get("id")
    if not task_id:
        fail(f"提交失败：{json.dumps(result)[:300]}")
    _record_accepted(args, "ark", task_id, image, model, (base, api_key))
    print(f"[ark] 任务已提交：{task_id}", file=sys.stderr)
    task = _poll(f"{endpoint}/{task_id}", headers, args.poll_interval, args.timeout,
                 status_path=("status",), expected_id=task_id)
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task)[:300]}")
    return _download_generated_video(url, args)


# ── provider: kling（快手可灵，JWT 鉴权）───────────────────
def _kling_jwt(access_key: str, secret_key: str) -> str:
    def b64url(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
    header = b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    now = int(time.time())
    payload = b64url(json.dumps({"iss": access_key, "exp": now + 1800, "nbf": now - 5}).encode())
    signing_input = f"{header}.{payload}".encode()
    sig = hmac.new(secret_key.encode(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{b64url(sig)}"


def generate_kling(args: argparse.Namespace, image: str | None) -> Path:
    ak = require_env("KLING_ACCESS_KEY")
    sk = require_env("KLING_SECRET_KEY")
    base = (os.environ.get("KLING_BASE_URL", "").strip() or DEFAULT_KLING_BASE).rstrip("/")
    token = _kling_jwt(ak, sk)
    headers = {"Authorization": f"Bearer {token}"}
    if image:
        endpoint = f"{base}/v1/videos/image2video"
        payload: dict[str, Any] = {"image": _image_to_data_or_url(image), "prompt": args.prompt or ""}
    else:
        endpoint = f"{base}/v1/videos/text2video"
        payload = {"prompt": args.prompt}
    if args.model:
        payload["model_name"] = args.model
    if args.duration:
        payload["duration"] = str(args.duration)
    if args.ratio:
        payload["aspect_ratio"] = args.ratio
    _put_audio(payload, None, args, "kling", args.model)
    print(f"[kling] 提交任务 {endpoint} ...", file=sys.stderr)
    result = _submit_video(args, "kling", (base, ak, sk), endpoint, headers, payload)
    if isinstance(result, Path):
        return result
    data = result.get("data") or {}
    task_id = data.get("task_id") or result.get("task_id")
    if not task_id:
        fail(f"提交失败：{json.dumps(result)[:300]}")
    _record_accepted(args, "kling", task_id, image, args.model or "", (base, ak, sk))
    print(f"[kling] 任务已提交：{task_id}", file=sys.stderr)
    query_base = endpoint  # 可灵查询与提交同路径 + /{task_id}
    task = _poll(f"{query_base}/{task_id}", headers, args.poll_interval, args.timeout,
                 status_path=("data", "task_status"), expected_id=task_id,
                 done=("SUCCEED", "SUCCEEDED", "SUCCESS"))
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task)[:300]}")
    return _download_generated_video(url, args)


# ── provider: openai-compatible ───────────────────────────
def generate_openai_compatible(args: argparse.Namespace, image: str | None) -> Path:
    api_key = require_env("VIDEO_API_KEY")
    base = require_env("VIDEO_BASE_URL").rstrip("/")
    model = resolve_model("openai-compatible", args.model, image=image is not None)
    payload: dict[str, Any] = {"model": model, "prompt": args.prompt or ""}
    if image:
        payload["image"] = _image_to_data_or_url(image)
    if args.duration:
        payload["seconds"] = args.duration
    if args.ratio:
        payload["size"] = args.ratio
    _put_audio(payload, None, args, "openai-compatible", model)
    headers = {"Authorization": f"Bearer {api_key}"}
    endpoint = f"{base}/videos"
    print(f"[openai-compatible] 提交任务 {endpoint}（model={model}）...", file=sys.stderr)
    result = _submit_video(args, "openai-compatible", (base, api_key), endpoint, headers, payload)
    if isinstance(result, Path):
        return result
    data = result.get("data")
    task_id = result.get("id") or (data.get("id") if isinstance(data, dict) else None)
    if task_id:
        _record_accepted(args, "openai-compatible", task_id, image, model, (base, api_key))
    # 同步返回 URL 则直接下载；否则轮询 /videos/{id}
    url = _find_video_url(result)
    if url:
        return _download_generated_video(url, args)
    if not task_id:
        fail(f"提交失败：{json.dumps(result)[:300]}")
    print(f"[openai-compatible] 任务已提交：{task_id}", file=sys.stderr)
    task = _poll(f"{endpoint}/{task_id}", headers, args.poll_interval, args.timeout,
                 status_path=("status",), expected_id=task_id)
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task)[:300]}")
    return _download_generated_video(url, args)


# ── provider: xhs-maas（小红书内网 happyhorse 文/图生视频）─────
def generate_xhs_maas(args: argparse.Namespace, image: str | None) -> Path:
    """小红书内网 MaaS：DashScope 风格异步，鉴权 api-key 头，全程直连（绕代理）。

    单端点 video-synthesis，t2v/i2v 靠 model 区分；轮询 GET /tasks/{id} 必须带
    body {"model": <model>}（否则返回误导性的 invalid token）；视频 URL 在 output.video_url。
    """
    api_key = require_env("XHS_MAAS_API_KEY")
    base = require_env("XHS_MAAS_VIDEO_BASE").rstrip("/")
    if image:
        model = resolve_model("xhs-maas", args.model, image=True)
        input_block: dict[str, Any] = {
            "prompt": args.prompt or "",
            "media": [{"type": "first_frame", "url": _image_to_data_or_url(image)}],
        }
    else:
        model = resolve_model("xhs-maas", args.model, image=False)
        input_block = {"prompt": args.prompt}
    params: dict[str, Any] = {"resolution": os.environ.get("XHS_MAAS_RESOLUTION", "720P")}
    if args.ratio:
        params["ratio"] = args.ratio
    if args.duration:
        params["duration"] = args.duration
    payload = {"model": model, "input": input_block, "parameters": params}
    _put_audio(payload, params, args, "xhs-maas", model)
    headers = {"api-key": api_key}
    endpoint = f"{base}/services/aigc/video-generation/video-synthesis"
    print(f"[xhs-maas] 提交任务 {endpoint}（model={model}）...", file=sys.stderr)
    result = _submit_video(args, "xhs-maas", (base, api_key), endpoint, headers, payload, direct=True)
    if isinstance(result, Path):
        return result
    task_id = (result.get("output") or {}).get("task_id")
    if not task_id:
        fail(f"提交失败：{result.get('message') or json.dumps(result, ensure_ascii=False)[:300]}")
    _record_accepted(args, "xhs-maas", task_id, image, model, (base, api_key))
    print(f"[xhs-maas] 任务已提交：{task_id}", file=sys.stderr)
    task = _poll(f"{base}/tasks/{task_id}", headers, args.poll_interval, args.timeout,
                 status_path=("output", "task_status"), expected_id=task_id,
                 payload={"model": model}, direct=True)
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task, ensure_ascii=False)[:300]}")
    return _download_generated_video(url, args, direct=True)


# ── provider: agnes（apihub.agnes-ai.com，OpenAI Videos 兼容创建 + 自定义端点轮询）──
def generate_agnes(args: argparse.Namespace, image: str | None) -> Path:
    """Agnes 视频：POST /v1/videos 返回 video_id；GET /agnesapi?video_id=&model_name= 轮询到
    status=completed，根级 url 为成片。默认带原生音频（prompt 描述声音，无开关字段）。外网走代理。"""
    api_key = require_env("AGNES_API_KEY")
    base = (os.environ.get("AGNES_BASE_URL", "").strip() or DEFAULT_AGNES_BASE).rstrip("/")
    poll_base = (os.environ.get("AGNES_POLL_BASE", "").strip() or DEFAULT_AGNES_POLL_BASE).rstrip("/")
    model = resolve_model("agnes", args.model, image=image is not None)
    seconds = "5"
    if args.duration:
        seconds = str(max(4, min(int(args.duration), 12)))   # flash 支持 4-12s
    payload: dict[str, Any] = {
        "model": model,
        "prompt": args.prompt or "",
        "seconds": seconds,
        "size": os.environ.get("AGNES_SIZE", "").strip() or "720P",   # flash 锁 720P
        "aspect_ratio": args.ratio or "16:9",
    }
    if image:
        payload["mode"] = "keyframe"          # 首帧控制的图生视频
        payload["first_frame"] = _image_to_data_or_url(image)
    else:
        payload["mode"] = "text"
    _put_audio(payload, None, args, "agnes", model)
    headers = {"Authorization": f"Bearer {api_key}"}
    endpoint = f"{base}/videos"
    print(f"[agnes] 提交任务 {endpoint}（model={model}）...", file=sys.stderr)
    result = _submit_video(args, "agnes", (base, poll_base, api_key), endpoint, headers, payload)
    if isinstance(result, Path):
        return result
    vid = result.get("video_id") or result.get("id") or result.get("task_id")
    if not vid:
        fail(f"提交失败：{json.dumps(result, ensure_ascii=False)[:300]}")
    _record_accepted(args, "agnes", vid, image, model, (base, poll_base, api_key))
    print(f"[agnes] 任务已提交：{vid}", file=sys.stderr)
    poll_url = (f"{poll_base}?video_id={urllib.parse.quote(str(vid))}"
                f"&model_name={urllib.parse.quote(model)}")
    task = _poll(poll_url, headers, args.poll_interval, args.timeout, status_path=("status",), expected_id=vid, agnes=True)
    url = _find_video_url(task)
    if not url:
        fail(f"任务完成但未找到视频 URL：{json.dumps(task, ensure_ascii=False)[:300]}")
    return _download_generated_video(url, args)


GENERATORS = {
    "dashscope": generate_dashscope,
    "ark": generate_ark,
    "kling": generate_kling,
    "openai-compatible": generate_openai_compatible,
    "xhs-maas": generate_xhs_maas,
    "agnes": generate_agnes,
}

PROVIDER_REQUIRED_ENV = provider_required_env("video")


def _mask(value: str) -> str:
    return "*" * len(value) if len(value) <= 8 else f"{value[:4]}…{value[-4:]}"


def cmd_check(args: argparse.Namespace) -> int:
    provider = resolve_provider(args.provider)
    print(f"provider = {provider}")
    ok = True
    for name, required in PROVIDER_REQUIRED_ENV[provider]:
        value = env_lookup(name)
        aliases = ENV_ALIASES.get(name, ())
        hint = f"（别名：{ '、'.join(aliases) }）" if aliases else ""
        tag = "必填" if required else "可选"
        if value:
            print(f"  [OK]   {name} [{tag}] = {_mask(value)}")
        elif required:
            ok = False
            print(f"  [缺失] {name} [{tag}] 未设置{hint}")
        else:
            print(f"  [默认] {name} [{tag}] 未设置（用内置默认值）")
    if ok:
        print("结果：配置完整，可以执行 text2video / image2video。")
        return 0
    print("结果：缺少必填配置，请补齐后再执行。", file=sys.stderr)
    return 1


def cmd_capabilities(args: argparse.Namespace) -> int:
    provider = resolve_provider(args.provider)
    print(json.dumps(provider_capabilities(provider, args.model), ensure_ascii=False, indent=2))
    return 0


def _norm_text(s: str) -> str:
    """归一化：繁体→简体（消除 ASR 常把中文转繁体导致的假阴性）+ 转小写 + 只留字母数字与 CJK（去标点/空格）。"""
    s = s or ""
    try:
        import zhconv  # 轻量纯 Python；缺了就跳过繁简归一（不影响英文/已简体）
        s = zhconv.convert(s, "zh-cn")
    except Exception:  # noqa: BLE001
        pass
    return "".join(ch for ch in s.lower() if ch.isalnum())


def dialogue_faithful_verdict(expected: str, heard: str, detected_lang: str | None,
                              expected_language: str, threshold: float = 0.9) -> tuple[bool, float, bool]:
    """纯函数：由「要求台词 vs ASR 听到的」判模型是否逐字忠实。返回 (faithful, similarity, language_ok)。
    忠实 = 语言正确 且 文本相似度 ≥ 阈值（默认 0.9，因要求「完全按照」）。便于单测。"""
    lang = str(detected_lang or "").lower()
    exp = (expected_language or "").split("-")[0].lower()
    language_ok = (not exp) or lang.startswith(exp)
    sim = difflib.SequenceMatcher(None, _norm_text(expected), _norm_text(heard)).ratio() if expected else 0.0
    faithful = bool(expected and language_ok and sim >= threshold)
    return faithful, round(sim, 3), language_ok


def cmd_probe_dialogue(args: argparse.Namespace) -> int:
    """真机探针：让配置的视频模型逐字说一句测试台词 → ASR 核对 → 判 dialogue_faithful 并缓存。
    忠实→短剧用原生对白直通；不忠实→短剧生成阶段不给台词（有口型+预留时长）、后期配音。"""
    provider = resolve_provider(args.provider)
    model = args.model
    text = args.text or "你好，这是一条视频原生对白测试。"
    language = args.language or "zh-CN"
    cap = provider_capabilities(provider, model)

    def _finish(faithful: bool, probe: dict) -> int:
        entry = {"dialogue_faithful": faithful, "probe": {**probe, "ts": int(time.time())}}
        _save_probe_cache(provider, model, entry)
        print(json.dumps({"provider": provider, "model": model,
                          "dialogue_faithful": faithful, **probe}, ensure_ascii=False, indent=2))
        print(f"\n结论：{provider}:{model or '默认'} 逐字忠实 = {faithful}（已写入 {_probe_cache_path()}）")
        if not faithful:
            print("→ 短剧将走「无台词生成 + 后期配音」（人物有口型+预留时长，不产出台词）。")
        print("如需手动覆盖，设 env：VIDEO_CAPABILITIES_JSON='"
              + json.dumps({f"{provider}:{model or ''}": {"dialogue_faithful": faithful}}, ensure_ascii=False) + "'")
        return 0

    if not cap.get("native_audio"):
        return _finish(False, {"skipped": "no_native_audio", "note": "该 provider/model 未声明原生音频，无法生成对白"})

    outdir = OUTPUTS_DIR / "_probe"
    _require_outputs()
    outdir.mkdir(parents=True, exist_ok=True)
    clip = outdir / f"probe_{provider}_{(model or 'default').replace('/', '_').replace(':', '_')}.mp4"
    scene = (getattr(args, "scene", None) or "").strip()
    if scene:
        # 用真实短剧画面 + native-first 契约压测（贴近实际生成，可测中英混杂等硬场景）
        prompt = (f"{scene}\n\n【音频硬约束】画面中的人物必须用{language}清晰地**逐字说出**："
                  f"「{text}」，口型与声音同步；不要改写、翻译、增删或重复台词；"
                  "台词之外只保留与动作同步的自然环境声，不加旁白或背景音乐。")
    else:
        prompt = (f"一个人物正对镜头说话，口型清晰、与声音同步，背景简单。"
                  f"必须用{language}逐字说出：「{text}」，不要改写、翻译、增删或重复。")
    gen_args = argparse.Namespace(
        provider=provider, model=model, prompt=prompt,
        duration=args.duration or 5, ratio=args.ratio or "9:16", audio="on",
        output=str(clip), poll_interval=10, timeout=args.timeout or 900,
        image=getattr(args, "image", None))
    image = None
    if args.mode == "i2v":
        if not gen_args.image:
            fail("--mode i2v 需要 --image 提供首帧图")
        image = gen_args.image
    print(f"[probe] 生成测试片段：{provider}:{model or '默认'} 说「{text}」…", file=sys.stderr)
    require_video_decoder()
    GENERATORS[provider](gen_args, image)

    asr = Path(__file__).resolve().parent / "asr.py"
    asr_out = outdir / "probe_asr.json"
    cp = subprocess.run([sys.executable, str(asr), "transcribe", "-i", str(clip),
                         "--model", args.asr_model or "base", "--format", "json", "-o", str(asr_out)],
                        capture_output=True, text=True)
    if cp.returncode != 0 or not asr_out.is_file():
        return _finish(False, {"error": "asr_failed", "asr_stderr": (cp.stderr or "").strip()[-400:],
                               "note": "ASR 失败，无法判定，保守判不忠实"})
    try:
        data = json.loads(asr_out.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _finish(False, {"error": "asr_bad_json"})
    heard = "".join(str(s.get("text") or "") for s in data.get("segments", []))
    detected = data.get("language")
    faithful, sim, lang_ok = dialogue_faithful_verdict(text, heard, detected, language, args.threshold)
    return _finish(faithful, {"expected": text, "heard": heard, "detected_language": detected,
                              "language_ok": lang_ok, "similarity": sim, "threshold": args.threshold,
                              "clip": str(clip), "asr_model": args.asr_model or "base"})


def cmd_text2video(args: argparse.Namespace) -> int:
    if not args.prompt or not args.prompt.strip():
        fail("--prompt 不能为空，请描述视频画面 / 镜头 / 风格。")
    require_video_decoder()
    out = GENERATORS[resolve_provider(args.provider)](args, None)
    print("生成完成：")
    print(out)
    return 0


def cmd_image2video(args: argparse.Namespace) -> int:
    if not args.image:
        fail("--image 不能为空（图生视频/数字人首帧驱动需要输入图）。")
    require_video_decoder()
    out = GENERATORS[resolve_provider(args.provider)](args, args.image)
    print("生成完成：")
    print(out)
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    """Read the task from its known provider without entering a generation path."""
    provider = resolve_provider(args.provider)
    task_id = args.task_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", task_id):
        fail("需要有效的原任务 ID。")
    record_id = os.environ.get("SUPERMARKETING_MEDIA_TASK_ID")
    if record_id is not None and (not record_id or not args.kind):
        fail("续取凭据需要原任务和原生成类型。")
    if provider == "kling" and not args.kind:
        fail("可灵续取需要 --kind 指明原任务是文生视频还是图生视频。")
    if provider in ("xhs-maas", "agnes") and not (args.model and args.model.strip()):
        fail(f"{provider} 续取需要 --model 提供原模型。")
    require_video_decoder()

    status_path = ("status",)
    options: dict[str, Any] = {}
    direct = provider == "xhs-maas"
    if provider == "kling":
        ak = require_env("KLING_ACCESS_KEY")
        sk = require_env("KLING_SECRET_KEY")
        token = _kling_jwt(ak, sk)
        base = (os.environ.get("KLING_BASE_URL", "").strip() or DEFAULT_KLING_BASE).rstrip("/")
        configuration = (base, ak, sk)
        task_url = f"{base}/v1/videos/{args.kind}/{task_id}"
        status_path = ("data", "task_status")
        options["done"] = ("SUCCEED", "SUCCEEDED", "SUCCESS")
    elif provider == "agnes":
        token = require_env("AGNES_API_KEY")
        base = (os.environ.get("AGNES_BASE_URL", "").strip() or DEFAULT_AGNES_BASE).rstrip("/")
        poll_base = (os.environ.get("AGNES_POLL_BASE", "").strip() or DEFAULT_AGNES_POLL_BASE).rstrip("/")
        configuration = (base, poll_base, token)
        query = urllib.parse.urlencode({"video_id": task_id, "model_name": args.model})
        task_url = f"{poll_base}?{query}"
    elif provider == "xhs-maas":
        token = require_env("XHS_MAAS_API_KEY")
        base = require_env("XHS_MAAS_VIDEO_BASE").rstrip("/")
        configuration = (base, token)
        task_url = f"{base}/tasks/{task_id}"
        status_path = ("output", "task_status")
        options["payload"] = {"model": args.model}
    elif provider == "dashscope":
        token = require_env("DASHSCOPE_API_KEY")
        base = (os.environ.get("DASHSCOPE_BASE_URL", "").strip() or DEFAULT_DASHSCOPE_BASE).rstrip("/")
        configuration = (base, token)
        task_url = f"{base}/tasks/{task_id}"
        status_path = ("output", "task_status")
    elif provider == "ark":
        token = require_env("ARK_API_KEY")
        base = (os.environ.get("ARK_BASE_URL", "").strip() or DEFAULT_ARK_BASE).rstrip("/")
        configuration = (base, token)
        task_url = f"{base}/contents/generations/tasks/{task_id}"
    else:
        token = require_env("VIDEO_API_KEY")
        base = require_env("VIDEO_BASE_URL").rstrip("/")
        configuration = (base, token)
        task_url = f"{base}/videos/{task_id}"

    if record_id is not None:
        try:
            _media_tasks().verify_profile(
                record_id, "video", task_id, args.output, provider, configuration,
                {"kind": args.kind, "model": args.model or ""})
        except ValueError as exc:
            fail(str(exc))

    headers = {"api-key": token} if direct else {"Authorization": f"Bearer {token}"}
    task = _poll(task_url, headers, args.poll_interval, args.timeout,
                 status_path=status_path, direct=direct, expected_id=task_id, agnes=provider == "agnes", **options)
    url = _find_video_url(task)
    if not url:
        fail("原任务没有返回可下载的视频地址。")
    output = download_video(url, Path(args.output), direct=direct, overwrite=record_id is None)
    _finish_generation(record_id, output)
    print("原任务视频已取回：")
    print(output)
    return 0


def _add_common(p: argparse.ArgumentParser, need_prompt: bool) -> None:
    p.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p.add_argument("--provider", help=f"provider（{ '/'.join(PROVIDERS) }），也可用 env VIDEO_PROVIDER")
    p.add_argument("--prompt", required=need_prompt, help="画面/镜头/风格描述")
    p.add_argument("--model", help="模型名（覆盖默认 / env）")
    p.add_argument("--duration", type=int, help="时长（秒，各家取值范围不同）")
    p.add_argument("--ratio", help="画幅比例，如 16:9 / 9:16 / 1:1")
    p.add_argument("--audio", choices=["auto", "on", "off"], default="auto",
                   help="原生音频：auto=按能力表开启，on=要求支持，off=显式关闭（默认 auto）")
    p.add_argument("-o", "--output", required=True,
                   help="输出视频路径；必须位于 outputs/<人类可读主题>/")
    p.add_argument("--poll-interval", type=int, default=10, help="轮询间隔秒（默认 10）")
    p.add_argument("--timeout", type=int, default=900, help="任务总超时秒（默认 900）")


def main() -> int:
    ap = argparse.ArgumentParser(description="AI 视频生成（文/图生视频，多 provider）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("text2video", help="文生视频")
    _add_common(p1, need_prompt=True)
    p1.set_defaults(func=cmd_text2video)

    p2 = sub.add_parser("image2video", help="图生视频 / 数字人首帧驱动")
    _add_common(p2, need_prompt=False)
    p2.add_argument("--image", required=True, help="输入图片（本地路径或 http URL）")
    p2.set_defaults(func=cmd_image2video)

    p3 = sub.add_parser("check", help="离线校验 provider 所需 env（不发请求）")
    p3.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p3.add_argument("--provider", help=f"provider（{ '/'.join(PROVIDERS) }）")
    p3.set_defaults(func=cmd_check)

    p4 = sub.add_parser("capabilities", help="打印统一模型能力协议（不发请求）")
    p4.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p4.add_argument("--provider", help=f"provider（{ '/'.join(PROVIDERS) }）")
    p4.add_argument("--model", help="模型名，用于读取 provider:model 覆盖")
    p4.set_defaults(func=cmd_capabilities)

    p5 = sub.add_parser("probe-dialogue",
                        help="真机探针：测配置模型能否逐字忠实生成台词，判 dialogue_faithful 并缓存（真发1次生成，计费）")
    p5.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p5.add_argument("--provider", help=f"provider（{ '/'.join(PROVIDERS) }），也可用 env VIDEO_PROVIDER")
    p5.add_argument("--model", help="模型名（覆盖默认 / env）")
    p5.add_argument("--text", help="测试台词（默认一句中文测试句；可含中英混杂压测）")
    p5.add_argument("--scene", help="真实短剧画面描述（给了就按 native-first 契约嵌入真实场景压测，而非温室短句）")
    p5.add_argument("--language", default="zh-CN", help="期望语言（默认 zh-CN；中英混杂时按主语言判、辅以文本相似度）")
    p5.add_argument("--mode", choices=["t2v", "i2v"], default="t2v", help="探针生成方式（默认 t2v，最省；i2v 需 --image）")
    p5.add_argument("--image", help="i2v 模式的首帧图")
    p5.add_argument("--duration", type=int, help="测试片段时长秒")
    p5.add_argument("--ratio", help="画幅，默认 9:16")
    p5.add_argument("--timeout", type=int, help="生成超时秒")
    p5.add_argument("--asr-model", dest="asr_model", default="base", help="faster-whisper 模型（默认 base）")
    p5.add_argument("--threshold", type=float, default=0.9, help="逐字忠实相似度阈值（默认 0.9）")
    p5.set_defaults(func=cmd_probe_dialogue)

    resume = sub.add_parser("resume", help="只查询并取回已提交的视频任务")
    resume.add_argument("--env-file", help="原供应方 .env；默认从营销项目根目录读取。")
    resume.add_argument("--provider", required=True, choices=PROVIDERS, help="原任务供应方")
    resume.add_argument("--task-id", required=True, help="原供应方任务 ID")
    resume.add_argument("--kind", choices=("text2video", "image2video"), help="原任务生成类型")
    resume.add_argument("--model", help="原任务模型")
    resume.add_argument("-o", "--output", required=True, help="位于 outputs/<主题>/ 的目标视频路径")
    resume.add_argument("--poll-interval", type=int, default=10, help="轮询间隔秒")
    resume.add_argument("--timeout", type=int, default=900, help="轮询超时秒")
    resume.set_defaults(func=cmd_resume)

    args = ap.parse_args()
    env_file = Path(args.env_file) if getattr(args, "env_file", None) else find_default_env_file()
    load_env_file(env_file)
    if getattr(args, "output", None):
        args.output = str(validate_output_path(args.output))
    with ExitStack() as stack:
        args.media_task_stack = stack
        if os.environ.get("EASEL_ROOT") and args.cmd in ("text2video", "image2video", "resume", "probe-dialogue"):
            stack.enter_context(_media_tasks().generation_writer())
        return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
