"""Explicit local adapters for installed skills. No command line or module name comes from the graph."""

from hashlib import sha256
from importlib import import_module
from inspect import getsource
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, __version__ as pillow_version

from . import sku_library
from .shared_objects import load_blob
from .skills_flow import Plugin
from .skills_flow.graph import digest

ROOT = Path(__file__).resolve().parents[1] / "skills"
MEME_FONT = "builtin/video-production/vendor/video-pipeline-sdk/assets/fonts/MaShanZheng-Regular.ttf"
ASSET_PERMISSIONS = ["asset.production", "asset.derive"]


def text(data, field, required=False):
    value = data.get(field, "")
    if (
        not isinstance(value, str)
        or len(value) > 50000
        or (required and not value.strip())
    ):
        raise ValueError(f"请提供有效的 {field} 文本，最多 50000 字")
    return value.strip()


def quality(ctx, data):
    from skills.shared.scripts.content_guard import BLOCK_CATEGORIES, SECRET_PATTERNS

    body = text(data, "body", True)
    title = text(data, "title")
    wording = title + "\n" + body
    # scan() also opens local .env files. Use only the shared public rule table.
    issues = []
    sensitive = False
    evidence = data.get("evidence")
    review_text = wording
    if isinstance(evidence, dict):
        review_text += "\n" + "\n".join(
            v for v in evidence.values() if isinstance(v, str)
        )
    for category, _, pattern, hint in SECRET_PATTERNS:
        if pattern.search(review_text):
            blocked = category in BLOCK_CATEGORIES
            sensitive |= blocked
            issues.append(("请移除敏感内容：" if blocked else "请人工核对：") + hint)
    if not title:
        issues.append("缺少标题")
    for match in re.finditer(
        r"全网第一|全网最低|百分之百|100[%％]|绝对有效|零风险|保证见效|彻底治愈",
        wording,
    ):
        issues.append("请核对依据或删除绝对化表述「" + match.group() + "」")
        if len(issues) >= 20:
            break
    if "evidence" in data:
        checker = import_module(
            "skills.builtin.skill-quality-gate.scripts.check_evidence"
        )
        result = checker.check_evidence(data["evidence"])
        if result["manualVerificationRequired"]:
            issues.append("明确疗效声明未提供佐证，请人工核实。")
    return dict(
        {} if sensitive else data,
        sensitiveContent=sensitive,
        issues=issues,
        needsReview=bool(issues),
        scope="离线核对标题、正文和证据中的敏感模式、表述及佐证。仍需人工审阅和单独发布授权。",
    )


def caption(ctx, data):
    body = text(data, "body", True)
    title = text(data, "title")
    cta = text(data, "cta")
    # Only arrange supplied wording. No inferred offer, endorsement or image description.
    paragraphs = list(dict.fromkeys(part for part in (title, body, cta) if part))
    return dict(data, caption="\n\n".join(paragraphs))


def condense(ctx, data):
    from skills.shared.scripts.wordcount import count

    body = text(data, "body", True)
    target = data.get("targetLength", 140)
    if type(target) is not int or not 1 <= target <= 10000:
        raise ValueError("targetLength 需要 1–10000 的整数")
    original = count(body)["social_count"]
    excerpt = body
    if original > target:
        lo, hi = 0, len(body)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if count(body[:mid])["social_count"] <= target:
                lo = mid
            else:
                hi = mid
        excerpt = body[:lo].rstrip()
        end = max(excerpt.rfind(mark) for mark in "。！？!?\n")
        if end >= 0:
            excerpt = excerpt[: end + 1].rstrip()
    return dict(
        data,
        body=excerpt,
        originalCount=original,
        socialCount=count(excerpt)["social_count"],
        truncated=body != excerpt,
    )


def source(db, ctx, data):
    owner = ctx["accountId"]
    if not owner:
        raise ValueError("请先选定图片所属经营账号")
    if (
        not isinstance(data.get("assetId"), str)
        or type(data.get("assetVersion")) is not int
    ):
        raise ValueError("请从素材库选择已授权制作的原图和版本")
    asset = sku_library.allow(db, data["assetId"], "production", owner)
    if asset["version"] != data["assetVersion"] or asset["digest"] != data.get(
        "assetDigest"
    ):
        raise ValueError("原图版本或摘要已变化，请重新选图")
    if asset["mime"] not in ("image/jpeg", "image/png", "image/webp"):
        raise ValueError("请使用 JPEG、PNG 或 WebP 静态图")
    return asset, load_blob(db, "blob", asset["digest"])


def render(raw):
    from skills.shared.scripts.img_enhance import cmd_enhance

    try:
        with Image.open(BytesIO(raw)) as image:
            if image.width * image.height > 8_000_000 or getattr(
                image, "is_animated", False
            ):
                raise ValueError("请使用 800 万像素以内的静态图")
            width, height = image.size
            image.verify()
        with TemporaryDirectory() as folder:
            original, output = Path(folder) / "original", Path(folder) / "enhanced.png"
            original.write_bytes(raw)
            cmd_enhance(
                SimpleNamespace(
                    input=str(original),
                    output=str(output),
                    scale=1.0,
                    denoise=False,
                    auto=True,
                    autocontrast=True,
                    sharpen=None,
                    contrast=None,
                    saturation=None,
                )
            )
            if output.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("增强图片超出 32 MiB，请选择较小原图")
            return output.read_bytes(), width, height
    except (SystemExit, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("图片无法解码或生成，请核对原件") from exc


def render_meme(raw, top, bottom):
    from skills.shared.scripts.meme_ops import CheckpointError, cmd_make

    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            width, height = image.size
            if (
                width > 4096
                or width * height > 8_000_000
                or getattr(image, "is_animated", False)
            ):
                raise ValueError("请使用宽度不超过 4096、800 万像素以内的静态图")
            image.verify()
        with TemporaryDirectory() as folder:
            original, output = Path(folder) / "original", Path(folder) / "meme.png"
            original.write_bytes(raw)
            cmd_make(
                SimpleNamespace(
                    input=str(original),
                    output=str(output),
                    font=str(ROOT / MEME_FONT),
                    layout="overlay",
                    top=top,
                    bottom=bottom,
                    no_upper=True,
                    stroke=None,
                    caption=None,
                )
            )
            return output.read_bytes(), width, height
    except (SystemExit, OSError, CheckpointError, Image.DecompressionBombError) as exc:
        raise ValueError("请核对原图和字体，或缩短上下配文后重试") from exc


def meme(ctx, data):
    top, bottom = text(data, "top"), text(data, "bottom")
    if not (top or bottom) or max(len(top), len(bottom)) > 80:
        raise ValueError("请至少填写一处配文，上下各最多 80 字")
    return _derive(
        ctx,
        data,
        "meme-generator:overlay:",
        "配文图",
        "memeAssetId",
        lambda raw: render_meme(raw, top, bottom),
    )


def enhance(ctx, data):
    return _derive(
        ctx, data, "image-enhance:auto:", "增强图", "enhancedAssetId", render
    )


def _derive(ctx, data, prefix, label, result_key, renderer):
    root = ctx["app"].OPERATING_ACCOUNTS.root
    asset_id = str(uuid5(NAMESPACE_URL, "sm/skill/image/" + ctx["actionId"]))
    signature = digest(
        [
            ctx["accountId"],
            ctx["flowId"],
            ctx["runId"],
            ctx["bindingGeneration"],
            ctx["frozen"],
            data,
        ]
    )
    transform = prefix + signature

    def receipt(db):
        asset = sku_library.allow(db, asset_id, "production", ctx["accountId"])
        if (
            asset["transform"] != transform
            or asset["parent"] != data["assetId"]
            or asset["version"] != 1
        ):
            raise ValueError("原动作的派生图或参数已变化，请核对原记录")
        load_blob(db, "blob", asset["digest"])
        return dict(
            data,
            assetId=asset_id,
            assetVersion=asset["version"],
            assetDigest=asset["digest"],
            parentAssetId=asset["parent"],
            **{result_key: asset_id},
        )

    with sku_library.connect(root) as db:
        asset, raw = source(db, ctx, data)
        if (
            not ctx["trial"]
            and db.execute("SELECT 1 FROM asset WHERE id=?", (asset_id,)).fetchone()
        ):
            return receipt(db)
    output, width, height = renderer(raw)
    ctx["guard"]()
    with sku_library.connect(root) as db:
        # Revalidate under the same write transaction that installs the derivative.
        asset, _ = source(db, ctx, data)
        if ctx["trial"]:
            return dict(
                data,
                preview=f"将生成 {width} × {height} 的{label}，保留原件",
                previewDigest=sha256(output).hexdigest(),
            )
        if not db.execute("SELECT 1 FROM asset WHERE id=?", (asset_id,)).fetchone():
            ctx["guard"]()
            sku_library.register_asset(
                db,
                account=ctx["accountId"],
                asset_id=asset_id,
                data=output,
                filename=label + ".png",
                content_type="image/png",
                sku=asset["sku"],
                variant=asset["variant"],
                batch="flow-" + asset_id,
                source="Skills Flow " + ctx["flowId"] + " / " + ctx["runId"],
                use="production",
                parent=asset["id"],
                transform=transform,
                visibility="accounts",
                authorized=set(),
            )
        return receipt(db)


# ID, label, local subset, inputs, outputs, function, additional installed files.
ADAPTERS = {
    "skill-quality-gate": (
        "内容检查",
        "离线检查敏感模式、标题、绝对化表述和可选证据。",
        ["title", "body", "evidence"],
        ["issues", "needsReview", "scope", "sensitiveContent"],
        quality,
        [
            "builtin/skill-quality-gate/scripts/check_evidence.py",
            "shared/scripts/content_guard.py",
        ],
    ),
    "copywriting": (
        "配文排版",
        "只排版用户提供的标题、正文和可选行动提示 cta，输出到 caption。",
        ["title", "body", "cta"],
        ["caption"],
        caption,
        [],
    ),
    "text-condenser": (
        "纯文本裁剪",
        "按社媒字数摘取原文，targetLength 默认为 140。",
        ["body", "targetLength"],
        ["body", "socialCount", "originalCount", "truncated"],
        condense,
        ["shared/scripts/wordcount.py"],
    ),
    "image-enhance": (
        "图片增强",
        "使用获准制作的图片，在本账号保存自动对比、锐化和调色后的派生图。",
        ["assetId", "assetVersion", "assetDigest"],
        ["assetId", "assetVersion", "assetDigest", "enhancedAssetId"],
        enhance,
        ["shared/scripts/img_enhance.py"],
    ),
    "meme-generator": (
        "图片配文",
        "在获准制作的静态图上叠加上下配文，至少填写一处，各最多 80 字。保留原图。",
        ["assetId", "assetVersion", "assetDigest", "top", "bottom"],
        ["assetId", "assetVersion", "assetDigest", "memeAssetId"],
        meme,
        [
            "shared/scripts/meme_ops.py",
            "shared/scripts/artifact_checkpoints.py",
            MEME_FONT,
        ],
    ),
}


def specification(skill_id):
    label, description, inputs, outputs, fn, scripts = ADAPTERS[skill_id]
    image_skill = fn in (enhance, meme)
    files = [
        ROOT / "builtin" / skill_id / "SKILL.md",
        *(ROOT / name for name in scripts),
    ]
    try:
        if any(
            p.is_symlink() or not p.resolve().is_relative_to(ROOT) or not p.is_file()
            for p in files
        ):
            raise OSError()
        # Keep established v1 pins for unchanged skills. Hash only the selected adapter's code.
        helpers = {
            quality: (quality, text),
            meme: (meme, render_meme, _derive, source, text),
        }
        revision = digest([getsource(f) for f in helpers[fn]]) if fn in helpers else 1
        version = digest(
            [
                revision,
                [sha256(p.read_bytes()).hexdigest() for p in files],
                pillow_version if image_skill else "",
            ]
        )
    except OSError:
        version = ""
    return dict(
        id=skill_id,
        label=label,
        description=description,
        inputs=inputs,
        outputs=outputs,
        version=version[:12],
        digest=version,
        available=bool(version),
        reason="" if version else "缺少本机内置技能或所需文件，请恢复安装",
        permissions=ASSET_PERMISSIONS if image_skill else [],
        effect="write" if image_skill else "read",
        cost=0,
    )


def freeze(config):
    key = config["skillId"]
    if not isinstance(key, str) or key not in ADAPTERS:
        raise ValueError("请选择支持本机执行的已安装技能")
    spec = specification(key)
    if not spec["available"]:
        raise ValueError(spec["reason"])
    return dict(
        skillId=key,
        **{k: spec[k] for k in ("version", "digest", "permissions", "effect", "cost")},
    )


def execute(ctx, inputs, config):
    if freeze(config) != ctx["frozen"]:
        raise ValueError("技能版本已变化，请重新核对")
    return ADAPTERS[config["skillId"]][4](ctx, inputs)


class LocalSkills(Plugin):
    def declaration(self):
        return dict(super().declaration(), skills=[specification(k) for k in ADAPTERS])

    def pinned_declaration(self, config):
        # An update to another adapter must not invalidate this skill's in-flight work.
        key = config["skillId"]
        selected = [specification(key)] if key in ADAPTERS else []
        return dict(super().declaration(), skills=selected)


def plugins():
    yield LocalSkills(
        kind="skill",
        label="执行技能",
        defaults={"skillId": ""},
        effect="write",
        permissions=ASSET_PERMISSIONS,
        freeze=freeze,
        run=execute,
        preview=execute,
    )
