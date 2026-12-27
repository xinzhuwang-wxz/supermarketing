#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""ai_image.py — 通用 AI 文生图 / 图生图 / 图像变体。

复用 Easel 已验证的 ecom-details-image/scripts/generate_image.py 约定：
  - OpenAI 兼容同步 API（/images/generations、/images/edits、/images/variations）
  - Agnes AI（base_url 主机名含 agnes）：无 /images/edits、/images/variations，
    文生图 / 图生图 / 变体统一打 /images/generations，输入图放 extra_body.image，
    size 用 1K/2K/3K/4K 档位 + 独立 ratio，n>1 客户端逐张循环
  - apimart.ai 异步轮询 API（提交任务 → 轮询 /tasks/<id> → 下载）
  - 自动检测模式：base_url 含 "apimart" → async，其他 → sync；也可 --mode 强制指定

配置来自环境变量或就近的 .env 文件（营销项目根目录）：
  - IMG_BASE_URL: API 根地址
  - IMG_MODEL:    图片模型名
  - IMG_API_KEY:  API key
兼容别名：
  - IMG_BASE_URL ← OPENAI_BASE_URL / OPENAI_API_BASE / BASE_URL
  - IMG_MODEL    ← OPENAI_IMAGE_MODEL / IMAGE_MODEL / OPENAI_MODEL
  - IMG_API_KEY  ← OPENAI_API_KEY / API_KEY

子命令：
  text2img    文生图：--prompt → 图片
  img2img     图生图/图像编辑：--prompt + --image → 新图
  variations  图像变体：--image → 多个变体
  resume      查询并取回已提交的异步任务
  check       离线校验配置状态（不发起任何网络请求）
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
from contextlib import ExitStack
from importlib import import_module
from tempfile import TemporaryDirectory
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from artifact_checkpoints import CheckpointError, atomic_output, file_digest
from model_registry import env_aliases, resolve_configured_env
from output_paths import PROJECT_ROOT, validate_output_path


ENV_BASE_URL = "IMG_BASE_URL"
ENV_MODEL = "IMG_MODEL"
ENV_API_KEY = "IMG_API_KEY"
ENV_ALIASES = env_aliases("image")

VALID_RATIOS = ("auto", "1:1", "3:2", "2:3", "4:3", "3:4", "5:4", "4:5",
                "16:9", "9:16", "2:1", "1:2", "21:9", "9:21")
VALID_RESOLUTIONS = ("1k", "2k", "4k")

PIXEL_TO_RATIO: dict[str, str] = {
    "1024x1024": "1:1", "2048x2048": "1:1",
    "1536x1024": "3:2", "2048x1360": "3:2",
    "1024x1536": "2:3", "1360x2048": "2:3",
    "1024x768": "4:3", "2048x1536": "4:3",
    "768x1024": "3:4", "1536x2048": "3:4",
    "1280x1024": "5:4", "2560x2048": "5:4",
    "1024x1280": "4:5", "2048x2560": "4:5",
    "1536x864": "16:9", "2048x1152": "16:9", "3840x2160": "16:9",
    "864x1536": "9:16", "1152x2048": "9:16", "2160x3840": "9:16",
    "2048x1024": "2:1", "2688x1344": "2:1", "3840x1920": "2:1",
    "1024x2048": "1:2", "1344x2688": "1:2", "1920x3840": "1:2",
    "2016x864": "21:9", "2688x1152": "21:9", "3840x1648": "21:9",
    "864x2016": "9:21", "1152x2688": "9:21", "1648x3840": "9:21",
}

MIME_MAP = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "webp": "image/webp", "gif": "image/gif"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MISSING_KEY_HINT = (
    "未配置 IMG_API_KEY，请在 .env 填入你的图像生成 API key"
    "（支持 OpenAI 兼容 / apimart）。示例 .env：\n"
    "  IMG_BASE_URL=https://api.openai.com/v1\n"
    "  IMG_MODEL=gpt-image-1\n"
    "  IMG_API_KEY=sk-你的key\n"
    "apimart 异步服务示例：\n"
    "  IMG_BASE_URL=https://api.apimart.ai/v1\n"
    "  IMG_MODEL=<apimart 图片模型>\n"
    "  IMG_API_KEY=<apimart key>"
)


def _require_outputs() -> None:
    if os.environ.get("EASEL_ROOT"):
        from easel.media_tasks import RestoredOutputsUnavailable, require_configured_outputs

        try:
            require_configured_outputs()
        except RestoredOutputsUnavailable as exc:
            fail(str(exc))


def fail(message: str, exit_code: int = 1) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(exit_code)


# ── 配置与环境 ──────────────────────────────────────────────

def strip_env_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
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
        fail(f"无法读取 .env 文件：{exc}")
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        # 宽松解析：跳过不符合 KEY=value 的行（不中断 check），只发警告。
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


def resolve_config(name: str) -> tuple[str, str | None]:
    """返回 (值, 命中的变量名)；未配置时返回 ("", None)。不报错，供 check 复用。"""
    return resolve_configured_env(os.environ, name, ENV_ALIASES.get(name, ()))


def require_config(name: str) -> str:
    value, _ = resolve_config(name)
    if value:
        return value
    if name == ENV_API_KEY:
        fail(MISSING_KEY_HINT)
    accepted = "、".join((name, *ENV_ALIASES.get(name, ())))
    fail(
        f"缺少配置 {name}。请在 .env 中设置 IMG_BASE_URL、IMG_MODEL、IMG_API_KEY；"
        f"也兼容这些变量名：{accepted}。"
    )
    return ""  # 不可达，安抚类型检查


def load_and_require() -> tuple[str, str, str, argparse.Namespace | None]:
    """加载 .env + 校验三项必需配置，返回 (base_url, model, api_key)。"""
    base_url = require_config(ENV_BASE_URL).rstrip("/")
    model = require_config(ENV_MODEL)
    api_key = require_config(ENV_API_KEY)
    return base_url, model, api_key, None


# ── 模式检测 / 尺寸 ──────────────────────────────────────────

def detect_mode(base_url: str, explicit_mode: str | None) -> str:
    if explicit_mode in ("sync", "async"):
        return explicit_mode
    if urllib.parse.urlsplit(base_url).hostname in {
        "api.apimart.ai", "api.apib.ai", "api.aiuxu.com", "api.aishuch.com",
    }:
        return "async"
    return "sync"


def detect_provider(base_url: str) -> str:
    """按 base_url 主机名识别非标准 provider。

    Agnes AI 是 OpenAI 兼容的「形状」但不兼容的实例：它没有 /images/edits 与
    /images/variations，文生图 / 图生图 / 多图合成统一打 /images/generations，
    输入图放在 extra_body.image（官方文档：docs/agnes-image-21-flash）。
    未识别的 base_url 一律返回 "openai"，走原有标准分支，零影响。
    """
    # 已知 Agnes 域名（官方文档 api.agnes-ai.cn；apihub.agnes-ai.com 见仓库内引用）。
    AGNES_DOMAINS = ("agnes-ai.cn", "agnes-ai.com")
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    # 对已知 Agnes 域名做精确后缀匹配，不用子串包含 —— 否则像
    # stagneschurch.com / magnes.com 这类「含 agnes 字母序列」的无关域名
    # 会被误判成 Agnes，被打到不存在端点的分支上全部报错（404）。
    # 反过来说也不能只写 agnes.ai：真实域名是 agnes-ai.cn / agnes-ai.com。
    for domain in AGNES_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return "agnes"
    return "openai"


def agnes_split_size(size: str, resolution: str) -> tuple[str, str]:
    """把 --size 拆成 Agnes 的档位式 size + 独立 ratio。

    Agnes 的 size 只认 1K/2K/3K/4K 档位，宽高比走独立的 ratio 参数；只给比例或
    像素都会被拒。像素按输出尺寸参考表归到最接近的档位；未识别的像素尺寸退回
    --resolution 档位并报错提示改用比例写法。
    """
    value = size.strip()
    if ":" in value:
        return resolution.upper(), value
    try:
        width, height = (int(part) for part in value.lower().split("x", 1))
    except ValueError:
        fail(f"Agnes 无法识别尺寸 '{size}'。请使用档位(size=1K/2K/3K/4K)、"
             f"比例(16:9 等)或像素尺寸(1024x1024 / 1920x1080 等)。")
        return "", ""
    if width <= 0 or height <= 0:
        fail(f"Agnes 尺寸 '{size}' 无效。")
        return "", ""
    ratio = PIXEL_TO_RATIO.get(value.lower())
    if ratio is None:
        # 官方：不支持的精确尺寸（如 1920x1080）会被标准化。本地按最大公约数化简。
        a, b = width, height
        while b:
            a, b = b, a % b
        ratio = f"{width // a}:{height // a}"
    max_edge = max(width, height)
    # 档位上界取官方输出尺寸参考表里各档的最大边（21:9 档：1568/3136/4704）。
    if max_edge <= 1568:
        tier = "1K"
    elif max_edge <= 3136:
        tier = "2K"
    elif max_edge <= 4704:
        tier = "3K"
    else:
        tier = "4K"
    return tier, ratio


def _agnes_generate(base_url: str, api_key: str, model: str, prompt: str,
                    args: argparse.Namespace, images: list[str] | None) -> list[Path]:
    """Agnes 统一生成入口：文生图 / 图生图 / 变体共用 /images/generations。

    - 输入图（Data URI 数组）放 extra_body.image，图生图必填；
    - 顶层不放 response_format / n / tags（Agnes 参数表未定义；response_format
      放 extra_body，n 传 >1 会 400「n 必须为 1」）；
    - 多张改为客户端循环，每次先保留已解码原件再申请下一张。
    """
    tier, ratio = agnes_split_size(args.size, args.resolution)
    extra: dict[str, Any] = {"response_format": "url"}
    if images:
        extra["image"] = images
    payload: dict[str, Any] = {
        "model": model, "prompt": prompt,
        "size": tier, "ratio": ratio, "extra_body": extra,
    }
    endpoint = _api_url(base_url, "images/generations")
    count = max(1, args.n)
    print(f"[sync/agnes] 提交生成请求到 {endpoint}"
          f"（size={tier} ratio={ratio}，共 {count} 张，逐张请求）...", file=sys.stderr)
    intent = _submit_intent(args.output, args.format, "agnes", base_url, api_key, [payload, count])
    if intent and intent.recovered:
        return intent.recovered

    def responses():
        for _ in range(count):
            result = http_post(endpoint, api_key, payload, timeout=180)
            data = result.get("data")
            if not isinstance(data, list) or len(data) != 1:
                fail("Agnes 单次请求未返回一张图片，请核对原请求和计费。")
            yield data[0]

    return _save_batch(responses(), args.output, args.format, count, intent, sequential=True)


def size_to_ratio(size: str) -> str:
    if ":" in size:
        return size
    lower = size.lower()
    if lower in PIXEL_TO_RATIO:
        return PIXEL_TO_RATIO[lower]
    fail(f"无法将像素尺寸 '{size}' 转换为比例。请直接使用比例格式，如 1:1、16:9、2:3。")
    return ""


# ── 图片编码 ──────────────────────────────────────────────

def _check_image(image_path: str) -> tuple[Path, str]:
    path = Path(image_path)
    if not path.is_file():
        fail(f"输入图片不存在：{image_path}")
    suffix = path.suffix.lower().lstrip(".")
    mime = MIME_MAP.get(suffix)
    if not mime:
        fail(f"不支持的图片格式：.{suffix}，仅支持 png/jpg/jpeg/webp/gif。")
    return path, mime


def encode_image_data_uri(image_path: str) -> str:
    path, mime = _check_image(image_path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        fail(f"无法读取输入图片：{exc}")
        return ""
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


# ── HTTP 工具 ──────────────────────────────────────────────

# 内网直连 opener（绕过环境代理）——外网代理常挡内网 MaaS
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _use_direct() -> bool:
    return os.environ.get("IMG_NO_PROXY", "").strip().lower() in ("1", "true", "yes", "on")


def _open(req: urllib.request.Request, timeout: int):
    fn = _NO_PROXY_OPENER.open if _use_direct() else urllib.request.urlopen
    return fn(req, timeout=timeout)


def _auth_header(api_key: str) -> dict[str, str]:
    """鉴权头：默认 Authorization: Bearer；IMG_API_KEY_HEADER 指定别的头名（如 api-key）则用原始 key。"""
    hdr = os.environ.get("IMG_API_KEY_HEADER", "").strip()
    if hdr and hdr.lower() != "authorization":
        return {hdr: api_key}
    return {"Authorization": f"Bearer {api_key}"}


def _api_url(base_url: str, path: str) -> str:
    """拼端点并按需追加 ?api-version=（IMG_API_VERSION，如 Azure/xhs-maas 网关需要）。"""
    url = f"{base_url}/{path.lstrip('/')}"
    ver = os.environ.get("IMG_API_VERSION", "").strip()
    if ver:
        url += ("&" if "?" in url else "?") + f"api-version={ver}"
    return url


def http_post(url: str, api_key: str, payload: dict[str, Any], timeout: int = 120) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body,
        headers={**_auth_header(api_key),
                 "Content-Type": "application/json", "User-Agent": UA},
        method="POST",
    )
    _require_outputs()
    try:
        with _open(request, timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        fail(f"接口返回 HTTP {exc.code}：{detail}")
    except urllib.error.URLError as exc:
        fail(f"无法连接接口：{exc.reason}")
    except (http.client.RemoteDisconnected, TimeoutError):
        fail("接口连接失败或超时，请核实原任务和计费。")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"接口返回的不是有效 JSON：{raw[:500]}")
        return {}
    if not isinstance(parsed, dict):
        fail("接口返回格式不正确：顶层结果不是对象。")
    return parsed


def http_get(url: str, api_key: str, timeout: int = 30) -> dict[str, Any]:
    request = urllib.request.Request(
        url, headers={**_auth_header(api_key), "User-Agent": UA}, method="GET",
    )
    try:
        with _open(request, timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        fail(f"查询接口返回 HTTP {exc.code}：{detail}")
    except (urllib.error.URLError, http.client.RemoteDisconnected, TimeoutError):
        fail("查询接口连接失败或超时。")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"查询接口返回的不是有效 JSON：{raw[:500]}")
        return {}
    return parsed


# ── 结果保存 ──────────────────────────────────────────────

def _suffix_from_url(url: str, fallback: str) -> str:
    path = urllib.parse.urlparse(url).path
    suffix = Path(path).suffix.lower().lstrip(".")
    if suffix in {"png", "jpg", "jpeg", "webp"}:
        return "jpg" if suffix == "jpeg" else suffix
    return fallback


def _write_image(image_bytes: bytes, out_path: Path) -> None:
    if not image_bytes:
        fail("图片数据为空，已保留现有输出。")
    _require_outputs()
    try:
        with atomic_output(out_path) as staged:
            staged.write_bytes(image_bytes)
            if os.environ.get("EASEL_ROOT"):
                _verify_image(staged)
            _require_outputs()
    except (CheckpointError, OSError) as exc:
        fail(f"无法写入图片：{exc}")


def _download_to(image_url: str, out_path: Path) -> None:
    parsed = urllib.parse.urlparse(image_url)
    if parsed.scheme not in ("http", "https"):
        fail(f"拒绝下载非 http(s) 协议的 URL：{parsed.scheme}")
    dl_req = urllib.request.Request(image_url, headers={"User-Agent": UA})
    try:
        with _open(dl_req, 120) as resp:
            image_bytes = resp.read()
    except urllib.error.URLError as exc:
        fail(f"无法下载图片：{getattr(exc, 'reason', exc)}")
    except http.client.HTTPException:
        fail("图片下载不完整，已保留现有输出。")
    except TimeoutError:
        fail("下载图片超时。")
    else:
        _write_image(image_bytes, out_path)


def _out_paths(output: str, count: int, fmt: str, prefix: str | None = None) -> list[Path]:
    """根据 --output 与数量生成输出路径列表。

    output 视为目录（不含扩展名）或单文件（含扩展名）。多张时以序号命名。
    """
    out = Path(output)
    is_file = out.suffix.lower().lstrip(".") in MIME_MAP or out.suffix != ""
    ts = prefix or time.strftime("%Y%m%d-%H%M%S")
    _require_outputs()
    paths: list[Path] = []
    if count == 1 and is_file:
        out.parent.mkdir(parents=True, exist_ok=True)
        return [out]
    # 目录模式（或多张）
    base_dir = out if not is_file else out.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    stem = out.stem if is_file else "image"
    ext = out.suffix.lstrip(".") if is_file else fmt
    for i in range(count):
        paths.append(base_dir / f"{stem}-{ts}-{i + 1:02d}.{ext}")
    return paths


def _stage_image(item, staging, index, fmt):
    if not isinstance(item, dict):
        fail(f"第 {index} 项缺少有效图片。")
    if encoded := item.get("b64_json"):
        if not isinstance(encoded, str):
            fail("b64_json 图片必须是字符串。")
        try:
            data = base64.b64decode("".join(encoded.split()), validate=True)
        except (ValueError, UnicodeError):
            fail(f"第 {index} 张图片无法解码。")
        source = staging / f"image-{index:02d}.{fmt}"
        _write_image(data, source)
    elif isinstance(item.get("url"), str) and item["url"]:
        source = staging / f"image-{index:02d}.{_suffix_from_url(item['url'], fmt)}"
        _download_to(item["url"], source)
    else:
        fail(f"第 {index} 项缺少图片内容或下载地址。")
    return source


def _save_batch(items, output, fmt, expected, intent, *, sequential=False):
    """Keep verified paid originals private until the complete batch can be published."""
    with ExitStack() as stack:
        try:
            staging = intent.image_staging() if intent else Path(stack.enter_context(TemporaryDirectory()))
            targets = _out_paths(output, expected, fmt, intent.path.stem[:12] if intent else None)
            staged = []
            failed = []
            for index, item in enumerate(items, 1):
                try:
                    source = _stage_image(item, staging, index, fmt)
                    _verify_image(source)
                    if intent:
                        intent.checkpoint_image(source)
                except SystemExit:
                    if sequential or expected == 1:
                        raise
                    failed.append(index)
                    continue
                if index <= expected:
                    target = targets[index - 1]
                    if not item.get("b64_json"):
                        target = target.with_suffix(source.suffix)
                    staged.append((source, target))
                else:
                    failed.append(index)
            if failed or len(staged) != expected:
                fail(f"要求 {expected} 张，核验通过 {len(staged)} 张。整批未交付，请从原请求核对图片和计费。")
            _publish_batch(staged)
            paths = [target for _, target in staged]
            if intent:
                intent.complete_sync(paths)
            return paths
        except (CheckpointError, OSError, ValueError):
            fail("图片批次未能完整核验，保留已登记原件，请从媒体任务核对。")


def save_sync_data(result: dict[str, Any], output: str, fmt: str, *, intent=None, expected=None) -> list[Path]:
    """保存 OpenAI 同步风格返回（data: [{b64_json | url}]）。"""
    data = result.get("data")
    if not isinstance(data, list) or not data:
        fail("接口返回中没有 data 图片数组，请按原请求核对计费。")
    return _save_batch(data, output, fmt, expected or len(data), intent)


# ── apimart 异步 ──────────────────────────────────────────

def _submit_intent(output, fmt, provider, base_url, api_key, payload):
    if not os.environ.get("EASEL_ROOT"):
        return None
    from easel.media_tasks import begin_submission
    try:
        return begin_submission("image", output, provider, (base_url, api_key),
                                [fmt, os.environ.get("IMG_API_VERSION", "").strip(), payload])
    except ValueError as exc:
        fail(str(exc))


def _finish_sync(result, args, intent):
    return save_sync_data(result, args.output, args.format, intent=intent, expected=args.n)


def run_async(base_url: str, api_key: str, payload: dict[str, Any],
              output: str, fmt: str, poll_interval: int, timeout: int) -> list[Path]:
    endpoint = _api_url(base_url, "images/generations")
    print(f"[async] 提交异步任务到 {endpoint}...", file=sys.stderr)
    intent = _submit_intent(output, fmt, "apimart", base_url, api_key, payload)
    if intent and intent.recovered:
        return intent.recovered
    result = http_post(endpoint, api_key, payload, timeout=30)

    code = result.get("code")
    if code and code != 200:
        error = result.get("error", {})
        fail(f"提交失败（code={code}）：{error.get('message', json.dumps(result))}")

    data = result.get("data")
    if not isinstance(data, list) or not data:
        fail(f"提交响应缺少 data 数组：{json.dumps(result)[:300]}")
    task_id = _valid_task_id(data[0].get("task_id") if isinstance(data[0], dict) else None)
    media_tasks = _media_tasks()
    with ExitStack() as stack:
        record_id = None
        if media_tasks is not None:
            try:
                record_id = media_tasks.record_accepted(
                    "image", task_id, output, "apimart", (base_url, api_key),
                    {"format": fmt, "model": payload["model"]}, generating=stack,
                )
                if intent:
                    intent.accepted(record_id)
            except (OSError, ValueError):
                print(f"原任务 {task_id} 已受理，本机未能登记；请保留原任务 ID。", file=sys.stderr)
        print(f"[async] 任务已提交: {task_id}，等待 15s 后开始轮询...", file=sys.stderr)
        time.sleep(15)
        return _collect_async_images(base_url, api_key, task_id, output, fmt, poll_interval, timeout,
                                     media_tasks, record_id)


def _media_tasks():
    try:
        return import_module("easel.media_tasks")
    except ModuleNotFoundError as exc:
        if exc.name not in {"easel", "easel.media_tasks"}:
            raise
        return None


def _valid_task_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        fail("缺少有效的原生图任务 ID。")
    return value


def _collect_async_images(base_url, api_key, task_id, output, fmt, poll_interval, timeout,
                          media_tasks, record_id):
    task_data = _poll_task(base_url, api_key, task_id, poll_interval, timeout)
    actual_time = task_data.get("actual_time", 0)
    cost = task_data.get("cost", 0)
    print(f"[async] 任务完成，耗时 {actual_time}s，费用 ${cost:.4f}", file=sys.stderr)

    paths = _save_async_images(task_data, output, fmt, record_id)
    if record_id is not None:
        media_tasks.finish_generation(record_id, paths)
    return paths


def _poll_task(base_url: str, api_key: str, task_id: str,
               poll_interval: int, timeout: int) -> dict[str, Any]:
    url = _api_url(base_url, f"tasks/{task_id}")
    start = time.time()
    while True:
        elapsed = time.time() - start
        if elapsed > timeout:
            fail(f"任务 {task_id} 超时（{timeout}s），请稍后手动查询。")
        result = http_get(url, api_key)
        task_data = result.get("data", {})
        if not isinstance(task_data, dict):
            fail("原任务返回格式不正确。")
        if any(key in task_data and str(task_data[key]) != task_id for key in ("task_id", "id")):
            fail("状态响应与原生图任务 ID 不一致。")
        status = task_data.get("status", "")
        if status == "completed":
            return task_data
        if status == "failed":
            error = task_data.get("error", {})
            fail(f"任务 {task_id} 失败：{error.get('message', json.dumps(task_data)[:300])}")
        progress = task_data.get("progress", 0)
        print(f"  轮询中... 状态={status} 进度={progress}% 耗时={elapsed:.0f}s", file=sys.stderr)
        time.sleep(poll_interval)


def _save_async_images(task_data: dict[str, Any], output: str, fmt: str,
                       record_id: str | None = None) -> list[Path]:
    result = task_data.get("result", {})
    images = result.get("images") if isinstance(result, dict) else None
    if not isinstance(images, list) or not images:
        fail("任务结果中缺少 images 数组。")
    targets = _out_paths(output, len(images), fmt, record_id[:12] if record_id else None)
    downloads = []
    for index, (img_item, path) in enumerate(zip(images, targets, strict=True), 1):
        url_list = img_item.get("url") if isinstance(img_item, dict) else None
        if not isinstance(url_list, list) or not url_list or not isinstance(url_list[0], str):
            fail(f"任务返回的第 {index} 张图片缺少下载地址。")
        url = url_list[0]
        downloads.append((url, path.with_suffix("." + _suffix_from_url(url, fmt))))

    if record_id is None:
        for url, path in downloads:
            _download_to(url, path)
    else:
        _store_managed_images(downloads)
    return [path for _, path in downloads]


def _verify_image(path):
    from PIL import Image

    try:
        with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as image:
            image.verify()
        with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        fail("任务返回的图片无效，已保留现有输出。")


def _store_managed_images(downloads: list[tuple[str, Path]]) -> None:

    parent = downloads[0][1].parent
    with TemporaryDirectory(prefix=".image-task-", dir=parent) as staging:
        staged = []
        for index, (url, target) in enumerate(downloads, 1):
            intermediate = Path(staging) / str(index)
            print(f"  下载原任务图片 {index}/{len(downloads)}", file=sys.stderr)
            _download_to(url, intermediate)
            _verify_image(intermediate)
            staged.append((intermediate, target))

        _publish_batch(staged)


def _publish_batch(staged):
    """Publish without replacing existing files, including files added during validation."""
    created = []
    try:
        for intermediate, target in staged:
            if target.is_symlink() or (target.exists() and file_digest(target) != file_digest(intermediate)):
                fail("原产物位置已有不同文件，已保留现有输出。")
        for intermediate, target in staged:
            _require_outputs()
            signature = file_digest(intermediate)
            try:
                with atomic_output(target, overwrite=False) as temporary:
                    shutil.copyfile(intermediate, temporary)
                    version = temporary.stat()
                    _require_outputs()
                created.append((target, version, signature))
            except FileExistsError:
                if target.is_symlink() or file_digest(target) != signature:
                    fail("原产物位置已有不同文件，已保留现有输出。")
    except BaseException as exc:
        # Roll back only files we just linked. Never unlink a replacement or a hand edit.
        for path, version, signature in created:
            try:
                if os.path.samestat(path.lstat(), version) and file_digest(path) == signature:
                    path.unlink()
            except OSError:
                pass
        if isinstance(exc, (OSError, CheckpointError)):
            fail("原任务图片未能完整发布，请从原任务核对。")
        raise


def cmd_resume(args: argparse.Namespace) -> None:
    task_id = _valid_task_id(args.task_id)
    base_url = require_config(ENV_BASE_URL).rstrip("/")
    api_key = require_config(ENV_API_KEY)
    model = args.model or require_config(ENV_MODEL)
    record_id = os.environ.get("SUPERMARKETING_MEDIA_TASK_ID")
    media_tasks = _media_tasks()
    if record_id is not None:
        if media_tasks is None:
            fail("当前运行环境找不到原媒体任务。")
        try:
            media_tasks.verify_profile(record_id, "image", task_id, args.output, "apimart",
                                       (base_url, api_key), {"format": args.format, "model": model})
        except (OSError, ValueError):
            fail("当前配置或产物位置与原媒体任务不一致。")
    _print_results(_collect_async_images(base_url, api_key, task_id, args.output, args.format,
                                        args.poll_interval, args.timeout, media_tasks, record_id))


# ── 子命令：text2img ──────────────────────────────────────

def cmd_text2img(args: argparse.Namespace) -> None:
    prompt = (args.prompt or "").strip()
    if not prompt:
        fail("prompt 不能为空。")
    base_url, model, api_key, _ = load_and_require()
    mode = detect_mode(base_url, args.mode)
    print(f"[text2img] 模式={mode} base_url={base_url} model={model}", file=sys.stderr)

    if mode == "async":
        payload: dict[str, Any] = {
            "model": model, "prompt": prompt, "n": args.n,
            "size": size_to_ratio(args.size), "resolution": args.resolution,
        }
        paths = run_async(base_url, api_key, payload, args.output, args.format,
                          args.poll_interval, args.timeout)
    elif detect_provider(base_url) == "agnes":
        paths = _agnes_generate(base_url, api_key, model, prompt, args, images=None)
    else:
        payload = {"model": model, "prompt": prompt, "n": args.n, "size": args.size}
        if args.quality:
            payload["quality"] = args.quality
        endpoint = _api_url(base_url, "images/generations")
        print(f"[sync] 提交生成请求到 {endpoint}...", file=sys.stderr)
        intent = _submit_intent(args.output, args.format, "openai", base_url, api_key, payload)
        if intent and intent.recovered:
            paths = intent.recovered
        else:
            paths = _finish_sync(http_post(endpoint, api_key, payload, timeout=180), args, intent)

    _print_results(paths)


# ── 子命令：img2img ───────────────────────────────────────

def cmd_img2img(args: argparse.Namespace) -> None:
    prompt = (args.prompt or "").strip()
    if not prompt:
        fail("prompt 不能为空。")
    base_url, model, api_key, _ = load_and_require()
    mode = detect_mode(base_url, args.mode)
    print(f"[img2img] 模式={mode} base_url={base_url} model={model} image={args.image}",
          file=sys.stderr)

    if mode == "async":
        if args.mask:
            fail("当前异步生图服务不支持 --mask 局部编辑，请改用支持遮罩的同步编辑服务。")
        # apimart：把参考图作为 image_urls 传入生成端点
        payload: dict[str, Any] = {
            "model": model, "prompt": prompt, "n": args.n,
            "size": size_to_ratio(args.size), "resolution": args.resolution,
            "image_urls": [encode_image_data_uri(args.image)],
        }
        paths = run_async(base_url, api_key, payload, args.output, args.format,
                          args.poll_interval, args.timeout)
    elif detect_provider(base_url) == "agnes":
        # Agnes 无 /images/edits：输入图放 extra_body.image，统一打 generations。
        # mask 是 OpenAI 局部编辑语义，Agnes 不支持，显式拒绝而不是静默丢图。
        if args.mask:
            fail("Agnes 不支持 --mask 局部编辑（无 /images/edits 端点）。")
        paths = _agnes_generate(base_url, api_key, model, prompt, args,
                                 images=[encode_image_data_uri(args.image)])
    else:
        paths = _post_edits_multipart(base_url, api_key, model, prompt, args)

    _print_results(paths)


def _post_edits_multipart(base_url: str, api_key: str, model: str,
                          prompt: str, args: argparse.Namespace) -> list[Path]:
    """OpenAI /images/edits multipart 上传。纯标准库手工拼 multipart body。"""
    path, mime = _check_image(args.image)
    try:
        img_bytes = path.read_bytes()
    except OSError as exc:
        fail(f"无法读取输入图片：{exc}")
        return {}
    fields = {"model": model, "prompt": prompt, "n": str(args.n), "size": args.size}
    files = [("image", path.name, mime, img_bytes)]
    if args.mask:
        mpath, mmime = _check_image(args.mask)
        try:
            files.append(("mask", mpath.name, mmime, mpath.read_bytes()))
        except OSError as exc:
            fail(f"无法读取 mask 图片：{exc}")
    return _generate_multipart(base_url, api_key, "images/edits", args, fields, files)


def _generate_multipart(base_url, api_key, route, args, fields, files):
    # Exclude the changing multipart boundary and retain only the exact input digests.
    inputs = [(key, name, mime, hashlib.sha256(data).hexdigest()) for key, name, mime, data in files]
    body, content_type = _encode_multipart(fields, files)
    endpoint = _api_url(base_url, route)
    print(f"[sync] 提交生成请求到 {endpoint}（multipart）...", file=sys.stderr)
    intent = _submit_intent(args.output, args.format, "openai", base_url, api_key, [route, fields, inputs])
    if intent and intent.recovered:
        return intent.recovered
    request = urllib.request.Request(
        endpoint, data=body,
        headers={**_auth_header(api_key),
                 "Content-Type": content_type, "User-Agent": UA},
        method="POST",
    )
    _require_outputs()
    try:
        with _open(request, 180) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        fail(f"图生图接口返回 HTTP {exc.code}：{detail}")
    except urllib.error.URLError as exc:
        fail(f"无法连接图生图接口：{exc.reason}")
    except (http.client.RemoteDisconnected, TimeoutError):
        fail("图生图接口连接失败或超时。")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"图生图接口返回的不是有效 JSON：{raw[:500]}")
        return {}
    if not isinstance(parsed, dict):
        fail("图生图接口返回格式不正确：顶层不是对象。")
    return _finish_sync(parsed, args, intent)


def _encode_multipart(fields: dict[str, str],
                      files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----EaselBoundary{int(time.time() * 1000)}"
    buf = bytearray()
    for name, value in fields.items():
        buf += f"--{boundary}\r\n".encode()
        buf += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        buf += f"{value}\r\n".encode()
    for field, filename, mime, data in files:
        buf += f"--{boundary}\r\n".encode()
        buf += (f'Content-Disposition: form-data; name="{field}"; '
                f'filename="{filename}"\r\n').encode()
        buf += f"Content-Type: {mime}\r\n\r\n".encode()
        buf += data
        buf += b"\r\n"
    buf += f"--{boundary}--\r\n".encode()
    return bytes(buf), f"multipart/form-data; boundary={boundary}"


# ── 子命令：variations ────────────────────────────────────

def cmd_variations(args: argparse.Namespace) -> None:
    base_url, model, api_key, _ = load_and_require()
    mode = detect_mode(base_url, args.mode)
    print(f"[variations] 模式={mode} base_url={base_url} model={model} image={args.image}",
          file=sys.stderr)

    if mode == "async":
        # apimart 无独立 variations 端点：用空/通用 prompt + 参考图走生成端点
        payload: dict[str, Any] = {
            "model": model,
            "prompt": args.prompt or "generate a variation of the reference image",
            "n": args.n, "size": size_to_ratio(args.size), "resolution": args.resolution,
            "image_urls": [encode_image_data_uri(args.image)],
        }
        paths = run_async(base_url, api_key, payload, args.output, args.format,
                          args.poll_interval, args.timeout)
    elif detect_provider(base_url) == "agnes":
        # Agnes 无 /images/variations：变体 = 带参考图的生成，统一打 generations。
        prompt = args.prompt or "generate a variation of the reference image"
        paths = _agnes_generate(base_url, api_key, model, prompt, args,
                                 images=[encode_image_data_uri(args.image)])
    else:
        path, mime = _check_image(args.image)
        try:
            img_bytes = path.read_bytes()
        except OSError as exc:
            fail(f"无法读取输入图片：{exc}")
            return
        fields = {"model": model, "n": str(args.n), "size": args.size}
        paths = _generate_multipart(base_url, api_key, "images/variations", args, fields,
                                    [("image", path.name, mime, img_bytes)])

    _print_results(paths)


# ── 子命令：check（离线，不发请求）──────────────────────────

def cmd_check(args: argparse.Namespace) -> None:
    base_url, base_from = resolve_config(ENV_BASE_URL)
    model, model_from = resolve_config(ENV_MODEL)
    api_key, key_from = resolve_config(ENV_API_KEY)

    print("=== ai-image 配置检查（离线，不发起任何请求）===")
    _report("IMG_BASE_URL", base_url, base_from, mask=False)
    _report("IMG_MODEL", model, model_from, mask=False)
    _report("IMG_API_KEY", api_key, key_from, mask=True)

    missing = [n for n, v in (("IMG_BASE_URL", base_url),
                              ("IMG_MODEL", model), ("IMG_API_KEY", api_key)) if not v]

    if base_url:
        mode = detect_mode(base_url.rstrip("/"), None)
        print(f"\n自动检测模式：{mode}"
              f"（base_url 含 apimart → async，否则 → sync；可用 --mode 覆盖）")

    if missing:
        print("\n[未就绪] 缺少：" + "、".join(missing))
        print("\n请在项目根目录 .env 中补齐：")
        print(MISSING_KEY_HINT)
        raise SystemExit(2)
    print("\n[就绪] 三项配置均已设置，可执行 text2img / img2img / variations。")


def _report(name: str, value: str, source: str | None, mask: bool) -> None:
    if not value:
        print(f"  [缺失] {name}：未设置")
        return
    shown = _mask(value) if mask else value
    via = "" if source == name else f"（来自别名 {source}）"
    print(f"  [已设置] {name} = {shown}{via}")


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}（长度 {len(value)}）"


# ── 公共 ──────────────────────────────────────────────────

def _print_results(paths: list[Path]) -> None:
    print("生成完成：")
    for path in paths:
        print(path)


# ── CLI ───────────────────────────────────────────────────

def _add_common_output(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--output", "-o", required=True,
                    help="输出路径：目录（多张自动编号）或含扩展名的单文件；必须位于 outputs/<人类可读主题>/。")
    sp.add_argument("--n", type=int, default=1, help="生成数量，默认 1。")
    sp.add_argument("--size", default="1024x1024",
                    help="尺寸。同步用像素（1024x1024 等），异步用比例（1:1、16:9 等）。默认 1024x1024。")
    sp.add_argument("--mode", choices=("sync", "async"),
                    help="API 模式。默认按 base_url 自动检测（含 apimart → async）。")
    sp.add_argument("--resolution", default="2k", choices=VALID_RESOLUTIONS,
                    help="异步模式分辨率档位，默认 2k。")
    sp.add_argument("--format", choices=("png", "jpeg", "webp"), default="png",
                    help="保存格式（无 URL 后缀时的兜底），默认 png。")
    sp.add_argument("--poll-interval", type=int, default=5, help="异步轮询间隔秒，默认 5。")
    sp.add_argument("--timeout", type=int, default=180, help="异步轮询超时秒，默认 180。")
    sp.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="通用 AI 文生图 / 图生图 / 图像变体（OpenAI 兼容同步 + apimart 异步）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p_t2i = sub.add_parser("text2img", help="文生图：--prompt → 图片")
    p_t2i.add_argument("--prompt", required=True, help="图片生成 Prompt。")
    p_t2i.add_argument("--quality", help="同步模式质量参数，如 low/medium/high。")
    _add_common_output(p_t2i)
    p_t2i.set_defaults(func=cmd_text2img)

    p_i2i = sub.add_parser("img2img", help="图生图/图像编辑：--prompt + --image → 新图")
    p_i2i.add_argument("--prompt", required=True, help="编辑/改图指令 Prompt。")
    p_i2i.add_argument("--image", required=True, help="输入图片路径。")
    p_i2i.add_argument("--mask", help="可选遮罩图（仅 OpenAI 同步 /images/edits 局部编辑用）。")
    _add_common_output(p_i2i)
    p_i2i.set_defaults(func=cmd_img2img)

    p_var = sub.add_parser("variations", help="图像变体：--image → 多个变体")
    p_var.add_argument("--image", required=True, help="输入图片路径。")
    p_var.add_argument("--prompt", help="可选：异步模式下的变体引导 Prompt。")
    _add_common_output(p_var)
    p_var.set_defaults(func=cmd_variations)

    p_resume = sub.add_parser("resume", help="只查询并取回原异步生图任务")
    p_resume.add_argument("--task-id", required=True, help="供应方原始任务 ID。")
    p_resume.add_argument("--output", "-o", required=True, help="任务原始输出路径。")
    p_resume.add_argument("--model", help="原任务模型，默认读当前配置。")
    p_resume.add_argument("--format", choices=("png", "jpeg", "webp"), default="png")
    p_resume.add_argument("--poll-interval", type=int, default=5)
    p_resume.add_argument("--timeout", type=int, default=180)
    p_resume.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p_resume.set_defaults(func=cmd_resume)

    p_chk = sub.add_parser("check", help="离线校验配置状态（不发起请求）")
    p_chk.add_argument("--env-file", help="指定 .env；默认从营销项目根目录读取。")
    p_chk.set_defaults(func=cmd_check)

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if getattr(args, "output", None):
        args.output = str(validate_output_path(args.output))
        for source in (getattr(args, "image", None), getattr(args, "mask", None)):
            if source and Path(source).resolve() == Path(args.output):
                fail("输出位置与原图或遮罩相同，请另存新图。")
        if getattr(args, "n", 1) < 1:
            fail("请指定正整数图片数量。")
    env_file = Path(args.env_file) if getattr(args, "env_file", None) else find_default_env_file()
    load_env_file(env_file)
    with ExitStack() as stack:
        if args.command != "check":
            if "EASEL_ROOT" not in os.environ:
                os.environ["EASEL_ROOT"] = str(PROJECT_ROOT)
                stack.callback(os.environ.pop, "EASEL_ROOT", None)
            stack.enter_context(_media_tasks().generation_writer())
        args.func(args)


if __name__ == "__main__":
    main()
