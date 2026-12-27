#!/usr/bin/env python3
"""Render a local publishing checklist from explicitly supplied material and rule evidence."""

import argparse
from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import OUTPUTS_DIR, PROJECT_ROOT, source_path, validate_output_path  # noqa: E402


FORMATS = {"text": "文字", "image": "图文", "video": "视频"}
RULES = {"title_max": "标题字符上限", "body_max": "正文字符上限", "image_max": "图片张数上限"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
PLACEHOLDERS = {"待补", "待补充", "待填写", "待定", "tbd", "todo", "placeholder", "…"}


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def text(data, key, default=""):
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须为文本")
    return value.strip()


def entries(data, key, item_type):
    value = data.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, item_type) for item in value):
        raise ValueError(f"{key} 列表格式有误")
    return value


def markdown(value):
    """Show supplied labels and excerpts as text without adding Markdown structure."""
    return re.sub(r"([\\`*_\[\]<>&!|])", r"\\\1", " ".join(value.split()))


def check_media(data, format_key):
    attached = {}
    needs_review = []
    for item in entries(data, "media", dict):
        raw_path = text(item, "path")
        kind = text(item, "kind")
        source = text(item, "source")
        if kind not in {"image", "video", "cover"} or not raw_path:
            raise ValueError("素材需要 path 和 image、video 或 cover 类型")
        path = source_path(raw_path, base=PROJECT_ROOT).resolve()
        if not path.is_file() or not path.stat().st_size:
            needs_review.append(f"{path.name} 无可读取的本机文件")
            continue
        if kind == "video" and path.suffix.lower() not in VIDEO_SUFFIXES:
            needs_review.append(f"{path.name} 不是本次检查支持的本机视频扩展名")
            continue
        if kind in {"image", "cover"}:
            try:
                with Image.open(path) as image:
                    image.verify()
            except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
                needs_review.append(f"{path.name} 无法识别为图片")
                continue
        attached.setdefault((kind, path), source)

    image_paths = {path for (kind, path) in attached if kind in {"image", "cover"}}
    video_present = any(kind == "video" for kind, _ in attached)
    cover_present = any(kind in {"image", "cover"} for kind, _ in attached)
    if format_key == "text" and not attached and not needs_review:
        return None, 0
    if format_key == "image" and not image_paths:
        check = Check("图文素材（含封面和配图）", "阻塞", "请补充本机可读取的图文图片。")
    elif format_key == "video" and not video_present:
        check = Check("视频素材（含封面）", "阻塞", "请补充本机视频文件及关联封面。")
    elif format_key == "video" and not cover_present:
        check = Check("视频素材（含封面）", "阻塞", "已找到本机视频文件，请补充可读取的封面图片。")
    elif needs_review or video_present or any(not source for source in attached.values()):
        check = Check("素材及来源", "待核验", "请人工复核下列素材和来源。")
    else:
        detail = "已读取图片并记录所提供的来源。" if format_key == "image" else "已登记本机素材及其来源。"
        check = Check("素材及来源", "通过", detail)
    details = [check.detail, *needs_review]
    details.extend(f"{path.name} · 来源：{source or '待补'}" for (_, path), source in attached.items())
    if video_present:
        details.append("视频编码和播放质量待人工检查。")
    if attached:
        details.append("素材授权及画面适用性由运营确认。")
    return Check(check.name, check.status, " ".join(details)), len(image_paths)


def platform_checks(data, platform, entry, lengths):
    matched = {}
    format_key = text(data, "format")
    for rule in entries(data, "rules", dict):
        key = text(rule, "check")
        if key not in RULES:
            raise ValueError("规则 check 仅支持 title_max、body_max、image_max")
        if key not in lengths or not platform or not entry:
            continue
        if (text(rule, "platform"), text(rule, "entry"), text(rule, "format")) != (platform, entry, format_key):
            continue
        if key in {"title_max", "body_max"} and text(rule, "unit") != "unicode_code_points":
            continue
        source = text(rule, "source")
        parsed = urlsplit(source)
        limit = rule.get("max")
        checked_on = text(rule, "checked_on")
        excerpt = text(rule, "excerpt")
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or not excerpt or not checked_on:
            continue
        date.fromisoformat(checked_on)
        if type(limit) is not int or limit < 1:
            raise ValueError(f"{key} 的 max 必须为正整数")
        if key in matched:
            raise ValueError(f"{key} 存在多条规则，请选择适用的一条")
        actual = lengths[key]
        matched[key] = Check(
            RULES[key], "通过" if actual <= limit else "阻塞",
            f"当前 {actual}，已提供规则上限 {limit}。依据：{source}（{checked_on}）「{excerpt}」。",
        )

    checks = [matched[key] for key in lengths if key in matched]
    if platform:
        pending = [RULES[key] for key in ("title_max", "body_max") if key not in matched]
        if format_key == "image":
            quantity = "图片数量下限" if "image_max" in matched else "图片数量要求"
            pending.extend([quantity, "图片规格"])
        elif format_key == "video":
            pending.extend(["视频时长", "视频及封面规格"])
        if pending:
            checks.append(Check("平台规则", "待核验", f"请按实际发布入口核对{'、'.join(pending)}。"))
    return checks


def render(data):
    """Build a checklist whose denominator is the number of displayed checks."""
    if not isinstance(data, dict):
        raise ValueError("输入必须为 JSON 对象")
    title = text(data, "title")
    body = text(data, "body")
    format_key = text(data, "format")
    if format_key not in FORMATS:
        raise ValueError("format 必须为 text、image 或 video")
    platform = text(data, "platform")
    entry = text(data, "entry")
    checks = []
    lengths = {}
    for key, label, value in (("title_max", "标题", title), ("body_max", "正文", body)):
        if value and value.casefold().strip("[]【】 ") not in PLACEHOLDERS:
            checks.append(Check(label, "通过", f"已提供 {len(value)} 个字符（按修剪首尾空白后的 Unicode 码点计）。"))
            lengths[key] = len(value)
        else:
            checks.append(Check(label, "阻塞", f"请填写可交付的{label}。"))

    media, image_count = check_media(data, format_key)
    if media:
        checks.append(media)
    if format_key == "image" and image_count:
        lengths["image_max"] = image_count

    tags = [tag.strip() for tag in entries(data, "tags", str) if tag.strip()]
    if tags:
        checks.append(Check("话题标签", "通过", f"已提供 {len(dict.fromkeys(tags))} 个不同标签。"))
    else:
        checks.append(Check("话题标签", "建议", "可按内容主题补充相关话题。"))
    if "？" in body or "?" in body:
        checks.append(Check("互动表达", "待核验", "正文含问号，请确认提问开放且与主题相关。"))
    else:
        checks.append(Check("互动表达", "建议", "如需引导评论，可加一个与主题相关的开放问题。"))
    if re.search(r"https?://|\]\(", body, re.IGNORECASE):
        checks.append(Check("正文链接或引用", "待核验", "请核对链接可达性及所引用的素材。"))
    checks.extend(platform_checks(data, platform, entry, lengths))

    passed = sum(check.status == "通过" for check in checks)
    verdict = "请先补齐阻塞项。" if any(check.status == "阻塞" for check in checks) else "当前材料可交人工确认。"
    lines = [
        "# 发布前检查清单", "", f"稿件：{markdown(title) if title else '未提供标题'}",
        f"形态：{FORMATS[format_key]} · 平台：{markdown(platform) if platform else '通用'}"
        f" · 入口：{markdown(entry) if entry else '待确认'}",
        "", f"本次检查通过 {passed} 项，共 {len(checks)} 项。{verdict}",
        "合计包含正文下方所列的通过、阻塞、建议与待核验项。",
        "本清单仅供本地人工检查与交接。", "",
    ]
    for status in ("阻塞", "待核验", "建议", "通过"):
        section = [check for check in checks if check.status == status]
        if section:
            lines.extend([f"## {status}", ""])
            lines.extend(f"- **{check.name}**：{markdown(check.detail)}" for check in section)
            lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="UTF-8 JSON 文件；省略时从标准输入读取")
    parser.add_argument("--output", help="另存新 Markdown 文件，例如 outputs/主题名/发布前检查.md")
    args = parser.parse_args()
    try:
        report = render(json.loads(args.input.read_text(encoding="utf-8")) if args.input else json.load(sys.stdin))
        if not args.output:
            sys.stdout.write(report)
            return
        if Path(args.output).suffix.lower() != ".md":
            raise ValueError("清单输出需使用 .md")
        target = validate_output_path(args.output, create_parent=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            candidate = Path(directory) / "checklist.md"
            candidate.write_text(report, encoding="utf-8")
            os.link(candidate, target)
        print(Path("outputs") / target.relative_to(OUTPUTS_DIR.resolve()))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"检查清单未保存：{exc}\n")


if __name__ == "__main__":
    main()
