# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Create a local handoff package without contacting a social platform."""
from __future__ import annotations

import html
import hashlib
import os
import tempfile
import json
import re
import zipfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from easel.article_copy import article_tags, article_text
from easel.file_lock import FileLock
from easel.harnesses.store import write_json

PLATFORMS = {
    "xiaohongshu": ("小红书", "https://creator.xiaohongshu.com/publish/publish?source=official"),
    "douyin": ("抖音", "https://creator.douyin.com/"),
    "kuaishou": ("快手", "https://cp.kuaishou.com/article/publish/video"),
    "weixin-channels": ("视频号", "https://channels.weixin.qq.com/platform/post/create"),
    "zhihu": ("知乎", "https://zhuanlan.zhihu.com/write"),
    "juejin": ("掘金", "https://juejin.cn/editor/drafts/new?v=2"),
    "twitter-x": ("推特 X", "https://x.com/compose/post"),
    "toutiao": ("今日头条", "https://mp.toutiao.com/profile_v4/graphic/publish"),
    "bilibili": ("B站", "https://member.bilibili.com/"),
    "wechat-oa": ("公众号", "https://mp.weixin.qq.com/"),
}
WORK_DOMAINS = {
    "xiaohongshu": ("xiaohongshu.com", "xhslink.com"),
    "douyin": ("douyin.com", "iesdouyin.com"),
    "kuaishou": ("kuaishou.com", "gifshow.com"),
    "weixin-channels": ("channels.weixin.qq.com",),
    "zhihu": ("zhihu.com",),
    "juejin": ("juejin.cn", "juejin.im"),
    "twitter-x": ("x.com", "twitter.com"),
    "toutiao": ("toutiao.com",),
    "bilibili": ("bilibili.com", "b23.tv"),
    "wechat-oa": ("mp.weixin.qq.com",),
}


def validate_work_link(platform: str, value: str) -> str:
    if platform not in PLATFORMS:
        raise ValueError("未知平台")
    link = value.strip()
    try:
        url = urlsplit(link)
        host = url.hostname or ""
        domains = WORK_DOMAINS[platform]
        if (url.scheme == "https" and url.port in (None, 443)
                and url.username is None and url.password is None
                and not any(character.isspace() or character == "\\" for character in link)
                and any(host == domain or host.endswith("." + domain) for domain in domains)):
            return link
    except ValueError:
        pass
    raise ValueError(f"请粘贴{PLATFORMS[platform][0]}的 HTTPS 作品链接")


MEDIA_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif",
                    ".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".flv", ".ts"}


def publishing_mode(settings: Mapping[str, str]) -> str:
    """Only an explicitly configured installation can offer automatic submission."""
    mode = settings.get("EASEL_PUBLISH_MODE", "").strip().lower()
    return "automated" if mode == "automated" else "manual"


def handoff_instructions(platform: str, media_folder: str = "media", *,
                         account_name: str = "", track_publication: bool = True) -> str:
    label, url = PLATFORMS[platform]
    target = f"\n目标经营账号：{account_name}。请在官方后台核对实际登录身份。\n" if account_name else ""
    completion = (
        "5. 到 SuperMarketing 填写作品链接，人工记录发布结果。\n"
        if track_publication
        else "5. 发布后可在 SuperMarketing 标记已人工发布，无需作品链接。\n"
    )
    return (
        f"{label} · 人工发布包\n{target}\n1. 解压此文件。\n2. 打开 {url}\n"
        f"3. 在官方页面登录、粘贴标题正文、上传 {media_folder} 中的素材，并核对话题。\n"
        "4. 检查预览，按实际情况在平台勾选「含 AI 生成内容」等创作声明，再亲自点击发布。\n"
        f"{completion}\n"
        "导出只生成交接包。登录凭证由官方平台管理。\n"
    )


def resolve_media(outputs: Path, media: list[str]) -> list[Path]:
    if len(media) > 32:
        raise ValueError("一次最多导出 32 个媒体文件")
    root = outputs.resolve()
    files: list[Path] = []
    for relative in dict.fromkeys(media):
        path = (root / relative).resolve()
        if root not in path.parents:
            raise ValueError("媒体路径超出内容库")
        parts = path.relative_to(root).parts
        if any(part.startswith(("_", ".")) for part in parts):
            raise ValueError("不能导出系统目录或隐藏文件")
        if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            raise ValueError("只能导出内容库中的图片或视频")
        files.append(path)
    if sum(path.stat().st_size for path in files) > 2 * 1024**3:
        raise ValueError("素材超过 2GB，请分批导出")
    return files


def article_with_tags(body: str, tags: str) -> str:
    """Match the editor's textWithTags, without interpreting hashtags as headings."""
    labels = (tag.strip().lstrip("#") for tag in re.split("[,，]", tags))
    extra = dict.fromkeys("#" + tag for tag in labels if tag and "#" + tag not in body)
    return body + "\n\n" + " ".join(extra) if extra else body


def article_body_html(body: str, images: list[dict], tags: str = "") -> str:
    """Render the editable body once for both manual export and WeChat draft creation."""
    import markdown

    source_links = set()
    source_lines = re.split(r"(?m)^##[ \t]+来源[ \t]*\r?$", body, maxsplit=1)
    if len(source_lines) == 2:
        section = re.split(r"(?m)^#{1,6}[ \t]+", source_lines[1], maxsplit=1)[0]
        for line in section.splitlines():
            match = re.fullmatch(r".+?[ \t]+·[ \t]+(https?://[^\s<>\x22\x27]+)", line.strip())
            if match:
                try:
                    address = urlsplit(match[1])
                    if address.hostname and not address.username and not address.password:
                        source_links.add(match[1])
                except ValueError:
                    pass

    def render(text: str) -> str:
        escaped = html.escape(text)
        # Markdown autolinks are generated only for the named public source lines.
        escaped = re.sub(
            r"(?m)^(.+?[ \t]+·[ \t]+)(https?://[^\s<>]+)[ \t]*$",
            lambda m: f"{m[1]}<{m[2]}>" if html.unescape(m[2]) in source_links else m[0],
            escaped,
        )
        markup = markdown.markdown(escaped, extensions=["sane_lists", "tables"])
        # Only explicit public source links and verified images are retained.
        def source_anchor(tag):
            href = re.fullmatch(r'<a href="([^"]*)">', tag[0])
            return tag[0] if href and html.unescape(href[1]) in source_links else '<a>'

        markup = re.sub(r'<a\b[^>]*>', source_anchor, markup)
        markup = re.sub(r'<img\b[^>]*>', '', markup)
        markup = markup.replace('<p>', '<p style="margin:0 0 1.2em;white-space:pre-line">')
        heading_style = (
            "margin:1.55em 0 .7em;padding-left:.55em;border-left:3px solid #98623a;"
            "font-size:1.14em;line-height:1.5;font-weight:700"
        )
        return re.sub(r"<(h[2-4])>", lambda tag: f'<{tag[1]} style="{heading_style}">', markup)

    paragraphs = re.split(r"\r?\n(?:[ \t]*\r?\n)+", body.strip()) if body.strip() else []
    blocks = []
    # Preserve Markdown lists spanning paragraphs by splitting only at image positions.
    start = 0
    if any(type(row["after"]) is not int or not 0 <= row["after"] <= len(paragraphs) for row in images):
        raise ValueError("正文图位超出稿件段落范围")
    for image in sorted(images, key=lambda row: row["after"]):
        after = image["after"]
        if after > start:
            blocks.append(render("\n\n".join(paragraphs[start:after])))
            start = after
        caption = html.escape(image["caption"])
        src = quote(image["file"])
        blocks.append(
            '<figure style="margin:20px 0 26px">'
            f'<img src="{src}" alt="{caption}" style="display:block;max-width:100%;height:auto;margin:0 auto">'
        )
        if caption:
            blocks.append(
                '<figcaption style="margin-top:8px;font-size:14px;line-height:1.6;text-align:center;color:#6f6660">'
                f'{caption}</figcaption>'
            )
        blocks.append('</figure>')
    blocks.append(render("\n\n".join(paragraphs[start:])))
    extra = article_with_tags(body, tags)[len(body):].strip()
    if extra:
        blocks.append(f'<p style="color:#536e92">{html.escape(extra)}</p>')
    return "".join(blocks)


def _article_preview(title: str, body: str, images: list[dict], cover: str | None, tags: str) -> str:
    photo = (f'<img src="{quote(cover)}" alt="封面" data-role="cover" '
             'style="display:block;width:100%;height:auto;margin:0 auto 22px">') if cover else ""
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>公众号排版预览</title><body><article style="max-width:680px;'
        'margin:32px auto;padding:0 20px;font:17px/1.9 system-ui,sans-serif;'
        'overflow-wrap:anywhere;color:#24211f">'
        f'{photo}<h1 style="font-size:24px;line-height:1.45">{html.escape(title)}</h1>'
        f'<section data-role="body">{article_body_html(body, images, tags)}</section>'
        '</article></body></html>'
    )


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _receipt(package: Path) -> Path:
    return package.with_name("." + package.name + ".json")


def verify_package_receipt(package: Path, manifest: dict) -> None:
    """A new package may not fall back to legacy access if its proof was lost."""
    receipt = _receipt(package)
    if "handoffDigest" not in manifest and not os.path.lexists(receipt):
        return
    if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 1024:
        raise ValueError("交接包回执缺失，请恢复原记录")
    proof = json.loads(receipt.read_text(encoding="utf-8"))
    if proof != {"handoffDigest": manifest.get("handoffDigest"), "sha256": _digest(package)}:
        raise ValueError("交接包与原回执不一致，请核对原记录")


def build_package(outputs: Path, platform: str, title: str, body: str,
                  tags: str, media: list[str], reviewed: bool, *, account_id: str = "",
                  account_name: str = "", track_publication: bool = True,
                  placements: dict[str, int] | None = None,
                  captions: dict[str, str] | None = None, binding_generation: int | None = None,
                  operation_id: str | None = None, media_hashes: list[str] | None = None,
                  before_commit=None) -> Path:
    if platform not in PLATFORMS:
        raise ValueError("未知平台")
    if reviewed is not True:
        raise ValueError("请先人工审核当前版本")
    title, body, tags = article_text(title), article_text(body), article_tags(tags)
    if not title.strip() and not body.strip():
        raise ValueError("标题或正文不能为空")
    root = outputs.resolve()
    files = resolve_media(root, media)
    destination = root / "_publish" / "manual"
    if destination.is_symlink() or destination.parent.is_symlink() or destination.resolve() != destination:
        raise ValueError("交接包目录无法核对")
    if account_id and (type(binding_generation) is not int or binding_generation < 0):
        raise ValueError("请核对交接账号的原绑定代次")
    if not account_id and binding_generation is not None:
        raise ValueError("请先选择交接账号")
    expected = media_hashes if media_hashes is not None else [_digest(path) for path in files]
    if len(expected) != len(files):
        raise ValueError("素材摘要与交接清单不一致")
    scope = [platform, account_id, binding_generation, title, body, tags, track_publication,
             media, expected, placements, captions, operation_id]
    identity = hashlib.sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    key = hashlib.sha256(operation_id.encode()).hexdigest() if operation_id else identity
    package = destination / f"easel-{platform}-{key[:12]}.zip"
    label, url = PLATFORMS[platform]
    metadata = {"platform": platform, "title": title, "tags": tags,
                "reviewed": True, "exportedAt": datetime.now(timezone.utc).isoformat(),
                "status": "ready_for_manual_submission", "officialUrl": url,
                "media": [f"media/{index:02d}_{path.name}" for index, path in enumerate(files, 1)]}
    article = None
    instructions = handoff_instructions(platform, account_name=account_name,
                                        track_publication=track_publication)
    if platform == "wechat-oa":
        images = []
        cover = None
        if placements is not None:
            names = list(dict.fromkeys(media))
            if placements.keys() - set(names) or set(names[1:]) - placements.keys():
                raise ValueError("正文配图与素材清单不一致，请核对图位")
            cover = metadata["media"][0] if names and names[0] not in placements else None
            for name, archived in zip(names, metadata["media"], strict=True):
                if name not in placements:
                    continue
                if type(placements[name]) is not int:
                    raise ValueError("正文图位应为段落序号")
                images.append({"file": archived, "after": placements[name],
                               "caption": (captions or {}).get(name, "")})
            images.sort(key=lambda row: row["after"])
            metadata.update(cover=cover, images=images)
            instructions += "\n解压后打开 article.html 核对正文图位与图注，保留同目录的 media 文件夹。\n"
            if cover:
                instructions += f"封面请单独上传 {cover}。\n"
        article = _article_preview(title, body, images, cover, tags)
        body = article_with_tags(body, tags)
    if account_id:
        metadata.update(accountId=account_id, bindingGeneration=binding_generation)
    metadata["handoffDigest"] = identity
    destination.mkdir(parents=True, exist_ok=True)
    with FileLock(destination / ("." + package.name + ".lock")):
        if os.path.lexists(package):
            if package.is_symlink() or not package.is_file() or package.stat().st_nlink != 1:
                raise ValueError("交接包位置已变化")
            verify_package_receipt(package, metadata)
            if before_commit:
                before_commit()
            return package
        receipt = _receipt(package)
        if os.path.lexists(receipt):
            raise ValueError("已存在原交接记录，文件缺失，请从原备份恢复")
        with tempfile.TemporaryDirectory(dir=destination, prefix=".handoff-") as stage:
            temp = Path(stage) / "draft.zip"
            with zipfile.ZipFile(temp, "x") as archive:
                for name, text in {"title.txt": title, "body.txt": body, "tags.txt": tags,
                                   "manifest.json": json.dumps(metadata, ensure_ascii=False, indent=2),
                                   "使用说明.txt": instructions}.items():
                    archive.writestr(name, text, compress_type=zipfile.ZIP_DEFLATED)
                for index, path in enumerate(files, 1):
                    checksum = hashlib.sha256()
                    with path.open("rb") as source, archive.open(metadata["media"][index-1], "w") as target:
                        for block in iter(lambda: source.read(1024 * 1024), b""):
                            checksum.update(block)
                            target.write(block)
                    if checksum.hexdigest() != expected[index-1]:
                        raise ValueError("素材已变化，请重新核对当前版本")
                if article is not None:
                    archive.writestr("article.html", article, compress_type=zipfile.ZIP_DEFLATED)
            proof = {"handoffDigest": identity, "sha256": _digest(temp)}
            if before_commit:
                before_commit()
            write_json(receipt, proof)
            try:
                temp.rename(package)
            except OSError:
                receipt.unlink(missing_ok=True)
                raise
            return package
