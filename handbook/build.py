#!/usr/bin/env python3
"""Build the handbook, verify generated files, or export a portable copy."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import struct
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
DOCS = ROOT.parent / "docs"
SLOT = "__CONTENT_JSON__"
SVG = "{http://www.w3.org/2000/svg}"
TAGS = set("""
p h2 h3 strong em b pre code ol ul li small span a div table thead tbody tr td th
figure figcaption blockquote br
""".split())
SVG_TAGS = set("""
svg title defs rect circle text g path polygon marker pattern line ellipse polyline image a
""".split())
ATTRS = set("""
aria-label class role
""".split())
SVG_ATTRS = ATTRS | set("""
cx cy d fill fill-opacity font-family font-size font-weight height href id marker-end markerHeight
markerWidth opacity orient patternUnits points r refX refY rx ry stroke stroke-dasharray
stroke-linecap stroke-linejoin stroke-width style text-anchor transform viewBox width x x1 x2 y y1 y2
""".split())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    require(not path.is_symlink(), f"{path.name} 不可使用符号链接")
    return path.read_text(encoding="utf-8")


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "目录中存在重复字段")
    return obj


def load_image(url):
    require(re.fullmatch(r"assets/[a-zA-Z0-9_-]+\.png", url), "插图必须使用 assets/文件名.png")
    path = DOCS / url
    require(not path.parent.is_symlink() and not path.is_symlink(), f"{url} 不可使用符号链接")
    data = path.read_bytes()
    require(data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and
            data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82") and len(data) >= 45, f"{url} PNG 文件损坏")
    return data


def check_body(body, ids, images):
    # Use XML syntax for a strict, small subset of HTML and inline SVG.
    require(body and not re.search(r"<[!?]|xmlns:|\ufffd", body), "正文为空或含不支持的标记")
    root = ElementTree.fromstring(f"<article>{body}</article>")
    for node in root.iter():
        if node is root:
            continue
        svg = node.tag.startswith(SVG)
        tag = node.tag.removeprefix(SVG)
        require(tag in (SVG_TAGS if svg else TAGS), f"不支持的元素 {tag}")
        attrs = SVG_ATTRS if svg else ATTRS | {"href"}
        require(node.attrib.keys() <= attrs, f"{tag} 含不支持的属性")
        for key, value in node.items():
            if key == "style":
                require(tag == "svg" and re.fullmatch(
                    r"(?:display:block;width:100%;)?min-width:\d+px(?:;font-family:[a-zA-Z, -]+)?", value
                ), "只允许 SVG 最小宽度和基础排版")
            if key in {"fill", "stroke", "marker-end"}:
                require(re.fullmatch(r"none|#[a-fA-F0-9]{3,8}|var\(--[a-z-]+\)|url\(#[\w-]+\)", value),
                        "SVG 只能引用图内资源")
            if key == "id":
                require(re.fullmatch(r"[a-zA-Z][\w-]*", value), "无效的图内 ID")
            if key == "href":
                require(tag in {"a", "image"}, "链接属性位置错误")
        url = node.get("href", "")
        if tag == "a":
            require(url.startswith("#/") and url[2:] in ids, f"无效的章节链接 {url}")
        elif tag == "image":
            require(f'href="{url}"' in body, "图片路径请用双引号并直接写文件名")
            if url not in images:
                images[url] = load_image(url)
            w, h = struct.unpack(">II", images[url][16:24])
            require((node.get("width"), node.get("height")) == (str(w), str(h)), f"{url} 图片尺寸不一致")
        elif tag == "figure":
            require(re.fullmatch(r"FIG\. [0-9]+", node.findtext("div/span", ""))
                    and node.findtext("div/b", "").strip() and node.findtext("figcaption", "").strip(),
                    "插图须有图号、标题和图注")
            drawing = node.find(SVG + "svg")
            require(drawing is not None and drawing.get("aria-label", "").strip(), "插图缺少 SVG 或无障碍说明")
        elif tag == "svg":
            names = [el.get("id") for el in node.iter() if "id" in el.attrib]
            refs = {v[5:-1] for el in node.iter() for v in el.attrib.values() if v.startswith("url(#")}
            require(len(names) == len(set(names)) and refs.issubset(names), "图内 ID 重复或引用缺失")


def check_sources(pages, repo):
    """Cross-check source references only when the project accompanies the handbook."""
    index = repo / "docs/skills.md"
    if not any(p.exists() for p in (repo / "apps", repo / "tools/skills.py", index)):
        return

    app = repo / "apps/marketing"
    builtin = app / "skills/builtin"
    expected = re.findall(
        r"^\|\s*\[([^\]]+)\]\(\.\./apps/marketing/skills/builtin/([\w-]+)/SKILL\.md\)",
        read(index), re.M,
    )
    ids = {slug for _, slug in expected}
    require(ids and len(ids) == len(expected), "docs/skills.md 缺少技能或有重复标识")
    for slug in ids:
        require((builtin / slug / "SKILL.md").is_file(), f"找不到技能声明 {slug}/SKILL.md")
    missing = {p.parent.name for p in builtin.glob("*/SKILL.md")} - ids
    require(not missing, f"docs/skills.md 未收录技能 {sorted(missing)}")

    skills, paths = [], []
    for page in pages:
        for link in re.findall(r"<code>(docs/[\w-]+\.md)</code>", page["body"]):
            require((repo / link).is_file(), f"{page['id']} 找不到 {link}")
        if not (page["id"].startswith("catalog-") or page["id"] == "system-map"):
            continue
        doc = ElementTree.fromstring(f"<article>{page['body']}</article>")
        if page["id"] == "system-map":
            paths = [node.text or "" for node in doc.findall(".//table/tbody/tr/td[2]/code")]
        else:
            skills.extend((row.findtext("td"), row.findtext("td[2]/code")) for row in doc.findall(".//tbody/tr"))

    require(len(skills) == len(expected), f"手册收录 {len(skills)} 项技能，docs/skills.md 收录 {len(expected)} 项")
    for n, (actual, wanted) in enumerate(zip(skills, expected), 1):
        require(actual == wanted, f"技能表第 {n} 项与 docs/skills.md 不一致，应为 {wanted[0]}（{wanted[1]}）")
    require(paths, "system-map 缺少实现入口表")
    for path in paths:
        require(re.fullmatch(r"(?:[\w-]+/)*[\w.-]+\.(py|tsx)", path) and (app / path).is_file(),
                f"system-map 找不到实现入口 apps/marketing/{path}")


def load_pages():
    catalog = json.loads(read(ROOT / "catalog.json"), object_pairs_hook=unique_fields)
    require(isinstance(catalog, list) and catalog, "目录须为非空数组")
    fields = {"id", "mode", "group", "title", "lead", "related"}
    ids = set()
    for n, row in enumerate(catalog, 1):
        require(isinstance(row, dict) and row.keys() == fields, f"目录第 {n} 项字段不完整")
        for key in fields - {"related"}:
            require(isinstance(row[key], str) and row[key].strip(), f"目录第 {n} 项缺少 {key}")
        slug = row["id"]
        require(re.fullmatch(r"[a-z][a-z0-9-]*", slug) and slug not in ids, f"目录第 {n} 项 ID 重复或无效")
        require(row["mode"] in ("guides", "architecture", "reference"), f"{slug} 分类错误")
        ids.add(slug)

    directory = ROOT / "pages"
    require(not directory.is_symlink(), "pages 目录不可使用符号链接")
    extra = {p.stem for p in directory.glob("*.html")} - ids
    require(not extra, f"目录未收录 {sorted(extra)}")
    numbers = set()
    images = {}
    for page in catalog:
        slug = page["id"]
        related = page["related"]
        require(isinstance(related, list) and all(isinstance(k, str) and k in ids for k in related)
                and len(set(related)) == len(related) and slug not in related, f"{slug} 关联章节无效")
        body = read(directory / f"{slug}.html").strip()
        try:
            check_body(body, ids, images)
        except (ElementTree.ParseError, ValueError) as exc:
            raise ValueError(f"pages/{slug}.html · {exc}") from exc
        for number in re.findall(r"<span>FIG\. (\d+)</span>", body):
            require(int(number) not in numbers, f"{slug} 图号重复 {number}")
            numbers.add(int(number))
        page["body"] = body
    check_sources(catalog, ROOT.parent)
    return catalog, images


def render(shell, pages):
    require(shell.count(SLOT) == 1 and f'id="content-data">{SLOT}</script>' in shell, "正文插槽无效")
    notice = re.search(r"<!-- SVG templates.*?-->", shell, re.S)
    require(notice and hashlib.sha256(notice[0].encode()).hexdigest() ==
            "1eae6d0e95ef9dbba38c9c1d68ccfbc5c26afd905eae1d3ec7c5edbb4af515f6",
            "请保留完整的图表来源和 MIT 授权原文")
    require(re.search(r'<a [^>]*id="repository"[^>]*href="https://[^"]+"', shell),
            "请保留离线仓库入口")
    require(not re.search(r"<(?:script|img|iframe|embed|link|video|audio|source)\b[^>]*\s(?:src|srcset)\s*=|"
                          r"<link\b(?![^>]*href=\"data:image/svg\+xml,)|@import\b|url\(\s*['\"]?https?:", shell, re.I),
            "模板禁止加载外部资源")
    payload = json.dumps(pages, ensure_ascii=False, separators=(",", ":"))
    for ch in "<>&\u2028\u2029":
        payload = payload.replace(ch, f"\\u{ord(ch):04x}")
    return shell.replace(SLOT, payload)


def portable(pages, images):
    urls = {url: "data:image/png;base64," + base64.b64encode(data).decode("ascii")
            for url, data in images.items()}

    def inline(match):
        return match[1] + urls[match[2]] + '"'

    results = []
    for page in pages:
        body = re.sub(r'(<image\b[^>]*?\shref=")([^"]+)"', inline, page["body"])
        require(not re.search(r'<image\s[^>]*href=(?!"data:image/png;base64,)', body), "图片未能内嵌")
        results.append({**page, "body": body})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="核对输出，无写入")
    parser.add_argument("--offline", type=Path, metavar="FILE", help="导出离线 HTML")
    parser.add_argument("--json", type=Path, metavar="FILE", help="导出合并的 JSON")
    args = parser.parse_args()
    pages, images = load_pages()
    shell = read(ROOT / "shell.html")
    site = DOCS / "index.html"
    outputs = [(site, render(shell, pages))]
    if args.offline:
        outputs.append((args.offline, render(shell, portable(pages, images))))
    if args.json:
        outputs.append((args.json, json.dumps(pages, ensure_ascii=False, indent=2) + "\n"))
    seen = set()
    for path, _ in outputs:
        dest = path.resolve()
        require(not path.exists() or path.is_file(), f"输出路径不是文件 {path}")
        require(not path.is_symlink() and dest not in seen, f"重复或不安全的输出路径 {path}")
        require(not dest.is_relative_to(ROOT) and not dest.is_relative_to(DOCS / "assets"), "输出不能覆盖源文件")
        seen.add(dest)
    for path, text in outputs:
        if args.check:
            require(path.is_file() and path.read_bytes() == text.encode("utf-8"), f"{path} 需重新生成")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
    print(f"{len(pages)} 篇 · {sum(p['body'].count('<figure') for p in pages)} 幅图 · {len(images)} 张 PNG")
    for path, _ in outputs:
        print(path)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
