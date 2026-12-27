"""Inspect local delivery bytes, never remote URLs or model-reported media counts."""

from hashlib import sha256
from io import BytesIO
import json
import mimetypes
import os
import re
from pathlib import Path
import subprocess
from unicodedata import normalize
from urllib.parse import urlsplit

from PIL import Image

from .runtime_control import media_environment, RuntimeControlError


def file_artifacts(outputs: Path, paths):
    """Resolve caller-authorized, relative output paths. Unreadable entries remain visible."""
    root = Path(outputs).resolve()
    for relative in paths:
        path = Path(relative)
        try:
            resolved = (root / path).resolve()
            if path.is_absolute() or not resolved.is_relative_to(root) or not resolved.is_file():
                raise ValueError
            raw = resolved.read_bytes()
        except (ValueError, OSError, RuntimeError):
            raw = b""
        yield {"name": path.name, "path": path.as_posix(), "content": raw}


def _tracks(content, details):
    try:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe",
                "-format_whitelist",
                "mov,matroska,webm,mp3,wav,ogg,aac,flac,mpeg,mpegts,avi",
                "-show_entries",
                "stream=codec_type,width,height,sample_rate:stream_disposition=attached_pic",
                "-of",
                "json",
                "pipe:0",
            ],
            input=content,
            capture_output=True,
            check=True,
            timeout=15,
            env=media_environment(os.environ),
        )
        streams = json.loads(probe.stdout)["streams"]
        video = next(
            (
                track
                for track in streams
                if track.get("codec_type") == "video"
                and track.get("width")
                and track.get("height")
                and not track.get("disposition", {}).get("attached_pic")
            ),
            None,
        )
        audio = sum(
            1
            for track in streams
            if track.get("codec_type") == "audio" and int(track.get("sample_rate", 0)) > 0
        )
        if details is not None:
            details["audioTracks"] = audio
            if video:
                details["dimensions"] = [video["width"], video["height"]]
        if video:
            return "video"
        if audio:
            return "audio"
    except (OSError, RuntimeControlError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return "invalid"


def _kind(name, content, details, extended):
    if not name.strip() or not content:
        return "invalid"
    mime = (mimetypes.guess_type(name)[0] or "").split("/")[0]
    if Path(name).suffix.lower() in (".ass", ".srt", ".vtt"):
        mime = "text"  # Some system MIME databases label ASS as video/x-ssa.
    if mime == "image":
        try:
            with Image.open(BytesIO(content)) as image:
                image.load()
                details["dimensions"] = list(image.size)
                if extended:
                    details["imageFormat"] = image.format
                    details["animated"] = bool(getattr(image, "is_animated", False))
                    if image.format == "PNG" and ("A" in image.getbands() or "transparency" in image.info):
                        low, high = image.convert("RGBA").getchannel("A").getextrema()
                        details["transparent"] = low < 255 and high > 0
            return "image"
        except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
            return "invalid"
    if mime in ("audio", "video"):
        return _tracks(content, details if extended else None)
    if mime == "text" or name.lower().endswith(".json"):
        try:
            text = content.decode("utf-8-sig").strip()
            if not text or "\0" in text or name.lower().endswith(".json") and not json.loads(text):
                return "invalid"
        except (ValueError, RecursionError):
            return "invalid"
    return "file"


def _source_id(item):
    if isinstance(item, dict):
        # Only local record identifiers or content hashes supplied by the owning
        # repository qualify. An arbitrary free-text id is not a source.
        if not _active(item) or item.get("verified", True) is not True:
            return None
        key = item.get("id")
        if (
            isinstance(key, str)
            and re.fullmatch(
                r"(?i)(?:[a-f0-9]{64}|[a-f0-9]{8}-?[a-f0-9]{4}-?[a-f0-9]{4}-?[a-f0-9]{4}-?[a-f0-9]{12})",
                key,
            )
            and len(set(key.replace("-", ""))) > 1
        ):
            return "id:" + key.lower().replace("-", "")
        item = item.get("url")
    if isinstance(item, str) and not re.search(r"[\s\\]", item.strip()):
        try:
            url = urlsplit(item.strip())
            if re.search(
                r"(?i)[?&](?:access_token|key|token|secret|signature|password|auth|cookie)=", url.geturl()
            ):
                return None
            if (
                url.scheme in ("http", "https")
                and url.hostname
                and "." in url.hostname
                and not url.username
                and not url.password
                and (url.port is None or url.port > 0)
            ):
                return url._replace(fragment="").geturl()
        except ValueError:
            pass
    return None


FOOTER = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?(?:来源|参考资料|参考文献|资料来源|出处|Sources?)(?:[：:].*|[ \t]*\r?)$"
)


def visible_body(body, title=""):
    """Count letters and numbers in prose, excluding metadata and markup."""
    text = re.sub(r"<!--[\s\S]*?-->|(?is:<(script|style)\b[^>]*>.*?</\1>)", "", body)
    text = re.sub(r"(?m)^\s*```[^\n]*\n[\s\S]*?^\s*```[^\n]*", "", text)
    lines = []
    for line in FOOTER.split(text, maxsplit=1)[0].splitlines():
        line = line.strip()
        if line == title.strip() or re.match(
            r"^(?:#{1,6}\s+|(?:\*\*)?(?:分享摘要|摘要|话题|标题|图注|图源|图片来源|许可|使用范围|配图|标签)(?:\*\*)?[：:])", line
        ):
            continue
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]*>|#[^\s#]+#?", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"https?://[^\s，。；！？）]+", "", line)
        lines.append(line)
    return sum(c.isalnum() for line in lines for c in line)


def substantive(value):
    if not isinstance(value, str):
        return False
    compact = "".join(c for c in value.casefold() if c.isalnum())
    if not compact or compact in {"none", "null", "na", "todo", "tbd", "unknown", "pending"}:
        return False
    return not re.fullmatch(
        r"(?:本篇|该图|原图|分享摘要|摘要|图注|来源|许可|图片|配图|正文图|授权|待处理|待补充?|待定|补充|"
        r"未知|待核实|未授权|未确认|占位符?|待填写|待授权|暂缺|暂无|无|无适用|不适用|无需|没有|未提供|待确认|待审)+",
        compact,
    )


def _compact(value):
    return (
        "".join(c for c in normalize("NFKC", value).casefold() if c.isalnum())
        if isinstance(value, str)
        else ""
    )


# A denial of this use overrides a positive-looking prefix. Restrictions on
# downstream use (e.g. no redistribution) are not a denial of the current use.
_NO_PERMISSION = re.compile(
    r"(?:未|没有|无法|不曾|不能|尚无|缺少|无)(?:能|经|获|得到|获得|获取|取得|确认|明确|落实|提供|查到|拿到|确认过|完成|拥有|任何|有效|到|相应|正式|书面|使用|原作者|作者|版权方|图片|此图|本次|本稿|公开|发布|的){0,6}(?:许可|授权|使用权|版权|权限|同意)"
    r"|(?:许可|授权|权限|版权|使用权|权利|图源|来源)(?:目前|状态|仍|已经|已|尚|暂|还|不|未|有待|需要|被){0,3}(?:取得不了|未取得|未获|未确认|不明确|不明|存疑|待定|未知|待核|待确认|待补|到期|过期|失效|撤销|撤回|拒绝|作废|缺失|未提供|尚无|尚未|没有|未落实|未完成|未拿到|未找到|待审批|未通过|待申请|申请中|待办|未到位|不清|不足)"
    r"|(?:待|需|须|正在|申请|等待|补办|另行|尚需)(?:获得|申请|确认|取得|核实|补|作者|版权方|的){0,3}(?:许可|授权|同意)"
    r"|(?:禁止|不得|不可|不允许|不同意|无权|不能)(?:用于|用在|授权给)(?:本稿|本次|本文|本篇|本账号|本号)"
    r"|(?:拒绝|禁止|不得|不可|不允许|不同意|无权|不能|未经允许)(?:本稿|本次|本文|用于|公开|直接|本篇|该图|在此){0,3}(?:使用|刊发|发布|发表|采用|配图)"
    r"|(?:拒绝|不予|不曾|未能)(?:给出|提供|发放|给予|同意)?(?:授权|许可)|(?:尚未|仍未|没有|无法|不愿)(?:给出|提供|给予|联系到)(?:作者|权利人)?(?:授权|许可)"
    r"|(?:notauthorized|unauthorized|unlicensed|no(?:permission|license)|permission(?:pending|denied)|licen[sc]e(?:expired|revoked|pending))"
)
_NO_VISUAL = re.compile(
    r"(?:不|暂不|未|缺少|尚无|没有|无|无法|没能|没|找不到)(?:能|找到|使用|提供|可用|合适|合规|可核实|可公开|相关|对应|可|的|有效|需要|适合|实际|上传|添加|制作|任何|附上|确认|文章|可供|本篇|本稿|正文){0,8}(?:正文图|图片|配图|插图|图像|图注|图源|素材|原图|图表|实图|图可用|图可配|图$)"
    r"|(?:正文图|配图|图片|图注|图源|原图|图片说明|实物)(?:尚|暂|仍|还|有){0,2}(?:未|暂无|待|缺失|不存在|找不到|不可用|无法|不合适)"
    r"|(?:以后|后续|待|需要|稍后|计划)(?:再|补|确认|添加|提供|制作|绘制|拍摄){0,3}(?:图注|配图|图片|原图|实图)"
    r"|(?:纯文字|纯文本|无图版|暂缺图|无需配图|noimage|notavailable|placeholder)"
)
_LICENSE_BASIS = re.compile(
    r"授权|许可|同意|使用权|可(?:以)?(?:使用|发布|刊发)|允许|限.{1,24}(?:使用|刊发|发布|采用)|"
    r"原创|原始(?:公开)?数据制图|自制|自行(?:绘制|拍摄|制图)|自绘|自产|自摄|手绘|自有|本人拍摄|版权归(?:本人|本号|我方)|"
    r"公共领域|公有领域|ccby|cc0|creativecommons|publicdomain|licensed|permissiongranted|owned|royaltyfree|"
    r"采访供图|官方供图"
)


# Scope exclusions are not evidence for the present use. Remove only
# clearly separate conditions, then require an independent basis.
_OTHER_USE = re.compile(
    r"未经(?:作者|本人|权利人)?(?:另行|书面)?(?:授权|许可|同意)(?:不得|禁止|不可)(?:转载|转发|二次使用|商用|再发布)"
    r"|(?<!本次)(?<!本稿)(?<!本篇)(?<!当前)(?<!此次)(?<!本文)"
    r"(?:其他用途|其他平台|另作他用|二次使用|二次分发|转载|转发|再发布|商用)"
    r"(?:时|前|权|尚|仍|另行|另|需|须|待|未|没有|获得|取得|申请|确认|经|作者|书面|的){0,10}"
    r"(?:(?:授权|许可|同意)(?:尚未取得|未取得|待核实|待确认|待核|已撤销|已撤回|未获批)?|复核|核实)"
)
_PENDING_USE = re.compile(
    r"(?:待|需|须|尚未|未完成|还要|尚待|请|前)(?:由)?(?:编辑|作者|版权方)?(?:再|另行|人工)?(?:复核|核实|核对|审核|确认许可|确认授权|确认使用权)"
    r"|(?:本次|本稿|本文|本篇|此次|当前)(?:转载|商用|发布|使用|刊发)?(?:尚未|仍未|未|没有)(?:获|获准|取得|获得)?(?:许可|授权|同意)"
    r"|(?:待核|待审|待确认|未核实|未确认|未获批|已撤销|已撤回|已失效|已到期|已过期|已收回|已取消|被取消|被收回)"
    r"|(?:撤销|撤回|收回|取消)(?:了)?(?:本次|本稿|本文|图片|使用|的)*(?:许可|授权|同意)"
    r"|(?:未|没有|尚未|不)(?:获|得到|取得|获得|给予|允许)?(?:本次|本稿|本文|本篇|此图|配图|图片|使用|刊发|发布|的){0,8}(?:许可|授权|同意)"
    r"|(?:不得|不可|不允许|禁止|不适用|不能)(?:于|用于)?(?:本次|本稿|本文|本篇|本账号|本号)"
    r"|(?:仅限|限于|仅供|仅授权|仅许可)(?:内部|个人|学习|预览|参考|其他平台|其他用途)"
)


def valid_license(value):
    compact = _OTHER_USE.sub("", _compact(value))
    return bool(
        substantive(value)
        and not _NO_PERMISSION.search(compact)
        and not _PENDING_USE.search(compact)
        and not _NO_VISUAL.search(compact)
        and _LICENSE_BASIS.search(compact)
    )


def valid_caption(value):
    compact = _compact(value)
    return bool(
        substantive(value)
        and any(c.isalpha() for c in compact)
        and not _NO_PERMISSION.search(compact)
        and not _NO_VISUAL.search(compact)
        and not re.fullmatch(
            r"(?:图|图示|图表|配图|图片|示意图|插图|参考图|如图所示|详见下图|正文图|封面|图注|示例|说明|image|photo|caption|待补|待填写|\d)+",
            compact,
        )
    )


def valid_visual_reason(value):
    if not valid_caption(value):
        return False
    compact = _compact(value)
    if len(re.findall(r"[^\W\d_]", compact)) < 4:
        return False
    # A stock rationale contains no information specific to this image.
    detail = re.sub(
        r"这张|这幅|该|此|一张|已经|使用|需要|选择|图片|配图|图表|插图|示意图|为了|可以|能够|用于|"
        r"方便|帮助|有助于|让|使|读者|用户|更好地?|更|直观地?|理解|了解|看懂|说明|辅助|展示|丰富|增加|增强|"
        r"提升|提高|改善|文章|本篇|本稿|正文|内容|文字|阅读|效果|体验|视觉|吸引力|可读性|美观|图文并茂|"
        r"信息|主题|相关|与|的|性|符合|通过|核对|审阅|已审核|没问题|没有问题|有助|具有|价值|有|能|可|图",
        "",
        compact,
    )
    return len(set(c for c in detail if c.isalpha())) >= 2


def _active(record):
    if record.get("enabled", True) is not True or record.get("revoked", False) is not False:
        return False
    if record.get("expired", False) is not False or record.get("authorized", True) is not True:
        return False
    return "licenseStatus" not in record or record["licenseStatus"] in (
        "authorized",
        "licensed",
        "owned",
        "granted",
    )


def valid_image_source(value, digest):
    if isinstance(value, dict):
        if not _active(value):
            return False
        if "label" in value:
            label = _compact(value["label"])
            if (
                not label
                or value.get("id") != digest
                or _NO_PERMISSION.search(label)
                or _NO_VISUAL.search(label)
                or not re.match(
                    r"本机生成|本地生成|手工原创|本人原创|作者原创|自主绘制|原创制图|自制图表|自制示意图|(?:内置)?imagegen",
                    label,
                )
            ):
                return False
    return bool(_source_id(value))


def _field_valid(placement, field):
    value = placement.get(field)
    if field == "source":
        return valid_image_source(value, placement["digest"])
    if field == "caption":
        return valid_caption(value)
    return valid_license(value)


def _current_image(placement):
    return placement.get("sha256", placement["digest"]) == placement["digest"]


def _proof(placement, field):
    return _active(placement) and _current_image(placement) and _field_valid(placement, field)


def image_issues(rule, layout):
    """Follow editor media order, independent of paragraph or credit order."""
    issues = []
    required = rule.get("evidence", [])
    for number, (image, entries) in enumerate(layout, 1):
        if image["role"] != rule.get("role", image["role"]) or image["kind"] != "image":
            continue
        fields = []
        placed = [entry for entry, located in entries if located]
        if not placed:
            fields.append("position")
        # Even if the paragraph is missing, show which credits already exist.
        credits = placed or [entry for entry, _ in entries]
        for key in ("source", "caption", "license"):
            if key in required and (
                not credits or any(not _current_image(p) or not _field_valid(p, key) for p in credits)
            ):
                fields.append(key)
        if required and "license" not in fields and any(not _active(p) for p in credits):
            fields.append("license")
        if fields:
            issues.append({"number": number, "fields": fields})
    return issues


MEDIA = {"images": "image", "videos": "video", "audio": "audio"}


def delivery_count(rule, records, placements, counts):
    kind = rule["kind"]
    if rule.get("metric") == "visible":
        return counts["visible"]
    if kind == "placements":
        eligible = set()
        rejected = set()
        for placement in placements:
            if placement["role"] != rule.get("role", placement["role"]):
                continue
            eligible.add(placement["digest"])
            if not all(_proof(placement, key) for key in rule.get("evidence", [])):
                rejected.add(placement["digest"])
        return len(eligible - rejected)
    if kind in MEDIA:
        return len(
            {
                item["digest"]
                for item in records
                if item["kind"] == MEDIA[kind] and item["role"] == rule.get("role", item["role"])
            }
        )
    return counts[kind]


def _visual_attachment(raw, records):
    """Bind the structured assessment to the complete set of current body images."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    if not isinstance(data, dict) or data.get("kind") not in ("source", "chart", "illustration"):
        return False
    if not valid_visual_reason(data.get("reason")):
        return False
    actual = [r["digest"] for r in records if r["kind"] == "image" and r["role"] == "body"]
    declared = data.get("originals")
    return bool(
        actual
        and len(set(actual)) == len(actual)
        and isinstance(declared, list)
        and all(isinstance(item, str) for item in declared)
        and sorted(declared) == sorted(actual)
    )


def inspect_delivery(artifacts, sources, placements, body, title, documents=None, *, layout=None):
    records = []
    reviews = []
    for item in artifacts:
        name = Path(item.get("name") or "").name
        raw = item.get("content")
        if not isinstance(raw, bytes):
            raw = b""
        path = Path(item.get("path") or item.get("name") or "").as_posix()
        details = {}
        records.append(
            dict(
                name=name,
                role=item.get("role") or "",
                size=len(raw),
                pathDigest=sha256(path.encode()).hexdigest(),
                kind=_kind(name, raw, details, documents is not None),
                **details,
                digest=sha256(raw).hexdigest(),
            )
        )
        if name == "visual_review.json":
            reviews.append((records[-1], raw))
        if documents is not None and records[-1]["kind"] == "file":
            documents.append((name, raw))
    covers = {r["digest"] for r in records if r["role"] == "cover"}
    for record in records:
        if record["role"] != "cover" and record["digest"] in covers:
            record["kind"] = "invalid"
    for record, raw in reviews:
        if len(reviews) != 1 or not _visual_attachment(raw, records):
            record["kind"] = "invalid"
    images = [r for r in records if r["kind"] == "image"]
    by_image = {}
    if layout is not None:
        for image in records:
            if image["role"] != "cover" and (image["kind"] == "image" or image["role"] == "body"):
                by_image[id(image)] = []
                layout.append((image, by_image[id(image)]))
    prose = FOOTER.split(body, maxsplit=1)[0].strip()
    paragraphs = re.split(r"\r?\n(?:[ \t]*\r?\n)+", prose)
    positions = []
    for p in placements:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        matches = [r for r in images if r["name"] == Path(p["name"]).name]
        if p.get("path") or "/" in p["name"]:
            if not isinstance(p.get("path", ""), str):
                continue
            path = Path(p.get("path") or p["name"]).as_posix()
            matches = [r for r in matches if r["pathDigest"] == sha256(path.encode()).hexdigest()]
        if len(matches) != 1 or matches[0]["role"] == "cover":
            continue
        image = matches[0]
        pos = p.get("position")
        located = type(pos) is int and 0 < pos <= len(paragraphs) and visible_body(paragraphs[pos - 1], title)
        entry = {**p, "role": image["role"], "digest": image["digest"]}
        if layout is not None:
            by_image[id(image)].append((entry, bool(located)))
        if located:
            positions.append(entry)
    counts = {
        "sources": len(set(filter(None, map(_source_id, sources)))),
        "visible": visible_body(body, title),
    }
    for key in (*MEDIA, "placements"):
        counts[key] = delivery_count({"kind": key}, records, positions, counts)
    return records, counts, positions
