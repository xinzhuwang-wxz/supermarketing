#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""doc_convert.py — Markdown → HTML / PDF / 长图 PNG（排版转换）。

把 Markdown 文稿排版成干净的 HTML、可打印 PDF、或适合社媒/存档的长图 PNG。
用 python-markdown 排版 + Chromium 打印/截图，无需 pandoc。

范围：MD → HTML / PDF / PNG（长图）。DOCX/PPT 等需 pandoc，不在此范围。

依赖：markdown，含图片时需 Pillow，PDF/PNG 需 playwright + chromium。

子命令：
    convert    Markdown → HTML/PDF/PNG（按输出后缀）
    selftest   自检

用法举例：
    doc_convert.py convert -i article.md -o out.html
    doc_convert.py convert -i article.md -o out.pdf
    doc_convert.py convert -i article.md -o out.png --width 800
"""
from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
import filecmp
from html import escape
from html.parser import HTMLParser
from io import BytesIO
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote, urlsplit

_CSS = """
:root{--fg:#24292f;--muted:#57606a;--border:#d0d7de;--code-bg:#f6f8fa;--accent:#0969da;}
*{box-sizing:border-box;}
body{margin:0;background:#fff;color:var(--fg);
  font-family:-apple-system,'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',
  'Helvetica Neue',Arial,sans-serif;line-height:1.75;font-size:17px;}
.page{max-width:{maxw}px;margin:0 auto;padding:48px 40px;}
h1,h2,h3,h4{line-height:1.35;margin:1.6em 0 .6em;font-weight:700;}
h1{font-size:1.9em;border-bottom:2px solid var(--border);padding-bottom:.3em;}
h2{font-size:1.5em;border-bottom:1px solid var(--border);padding-bottom:.25em;}
h3{font-size:1.25em;} p{margin:.8em 0;}
a{color:var(--accent);text-decoration:none;}
code{background:var(--code-bg);padding:.15em .4em;border-radius:5px;font-size:.9em;
  font-family:'SF Mono',Consolas,monospace;}
pre{background:var(--code-bg);padding:16px;border-radius:8px;overflow:auto;}
pre code{background:none;padding:0;}
blockquote{margin:.8em 0;padding:.2em 1em;color:var(--muted);
  border-left:4px solid var(--border);}
table{border-collapse:collapse;margin:1em 0;width:100%;}
th,td{border:1px solid var(--border);padding:8px 12px;text-align:left;}
th{background:var(--code-bg);} img{max-width:100%;height:auto;border-radius:8px;}
ul,ol{padding-left:1.6em;} li{margin:.3em 0;} hr{border:none;border-top:1px solid var(--border);}
@media print {
  tr, img { break-inside: avoid; page-break-inside: avoid; }
  img { max-height: 250mm; object-fit: contain; }
}
"""

_HTML = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{css}</style></head>
<body><div class="page">{body}</div></body></html>"""


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _image_uri(src: str, root: Path | None) -> str:
    try:
        from PIL import Image
    except ImportError:
        _die("含图片的文稿需要 Pillow，请检查本机安装", 3)

    inline = re.fullmatch(r"data:image/(?:png|jpeg|gif|webp|bmp);base64,(.+)", src, re.I)
    if inline:
        try:
            data = b64decode(inline[1], validate=True)
        except ValueError as error:
            raise ValueError("内嵌图片的 Base64 内容不完整") from error
    else:
        name = unquote(src, errors="strict")
        if (
            not root
            or not name
            or not name.isprintable()
            or name.startswith(("//", "\\"))
            or (urlsplit(name).scheme and not Path(name).is_absolute())
        ):
            raise ValueError("请使用稿件目录内的图片，不能加载远程或不可信图片")
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("图片超出稿件目录，请将获准使用的图片放入同目录或子目录")
        if not path.is_file():
            raise ValueError(f"缺少文稿图片：{name}")
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            raise ValueError("请使用 PNG、JPEG、WebP、GIF 或 BMP 图片")
        data = path.read_bytes()

    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP", "GIF", "BMP"]) as image:
            mime = Image.MIME[image.format]
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("图片不完整或无法解码，请检查原图") from error
    return f"data:{mime};base64,{b64encode(data).decode('ascii')}"


def _link(value: str) -> bool:
    if any(c.isspace() or not c.isprintable() or c == "\\" for c in value):
        return False
    try:
        link = urlsplit(value)
    except ValueError:
        return False
    return (
        value.startswith("#")
        or link.scheme == "mailto"
        or (link.scheme in ("http", "https") and bool(link.hostname) and link.username is None)
    )


class _Document(HTMLParser):
    """Rebuild static Markdown markup, including its raw HTML and attribute extensions."""

    tags = set(
        (
            "h1 h2 h3 h4 h5 h6 p br hr em strong b i s del ins mark u sub sup a img pre code "
            "blockquote cite abbr kbd samp var ul ol li dl dt dd table thead tbody tfoot tr th td "
            "caption div span figure figcaption section article aside header footer small"
        ).split()
    )

    def __init__(self, root):
        super().__init__()
        self.root = root
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {
            "script",
            "style",
            "iframe",
            "object",
            "embed",
            "base",
            "meta",
            "link",
            "svg",
            "picture",
            "source",
        }:
            raise ValueError(f"文稿含有不支持的嵌入内容 <{tag}>，请改用静态文字或本地图片")
        if tag not in self.tags:
            return
        fields = dict(attrs)
        safe = {
            k: v
            for k, v in fields.items()
            if k in {"id", "title", "alt", "class", "colspan", "rowspan", "start"} and v
        }
        if tag == "img":
            if sum(k == "src" for k, _ in attrs) != 1 or "srcset" in fields:
                raise ValueError("请为每个图片标签提供一个本地 src")
            safe["src"] = _image_uri(fields.get("src") or "", self.root)
        if tag == "a" and _link(fields.get("href") or ""):
            safe["href"] = fields["href"]
        if tag in {"th", "td"}:
            align = re.fullmatch(r"text-align:\s*(left|right|center);?", fields.get("style") or "")
            if align:
                safe["align"] = align[1]
        attributes = "".join(f' {k}="{escape(v)}"' for k, v in safe.items())
        self.parts.append(f"<{tag}{attributes}>")

    def handle_endtag(self, tag):
        if tag in self.tags and tag not in {"img", "br", "hr"}:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(escape(data, quote=False))


def md_to_html(md_text: str, title: str, maxw: int, *, root: Path | None = None) -> str:
    """Render Markdown and embed verified images relative to the input document."""
    try:
        import markdown
    except Exception as e:
        _die(f"需要 markdown 库：{e}（pip install markdown）", 3)
    body = markdown.markdown(
        md_text,
        extensions=["extra", "tables", "fenced_code", "toc", "sane_lists", "nl2br", "admonition"],
    )
    document = _Document(root.resolve() if root else None)
    document.feed(body)
    document.close()
    return _HTML.format(
        title=escape(title), css=_CSS.replace("{maxw}", str(maxw)), body="".join(document.parts)
    )


def _render(document: str, out: Path, kind: str, width: int) -> bool:
    try:
        from playwright.sync_api import Error, sync_playwright
    except Exception as e:
        _die(f"{kind} 需要 playwright：{e}（pip install playwright && playwright install chromium）", 3)
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
        except Error:
            _die("无法启动本机 Chromium，请检查浏览器安装。原稿与已有成品保持不变", 3)
        page = b.new_page(viewport={"width": width, "height": 1200}, device_scale_factor=2,
                          offline=True, java_script_enabled=False)
        page.set_content(document, wait_until="load", timeout=30000)
        if not page.evaluate("Array.from(document.images).every(i=>i.complete && i.naturalWidth && i.naturalHeight)"):
            raise ValueError("浏览器未能读取全部图片，未导出文件")
        if kind == "pdf":
            try:
                page.pdf(path=str(out), format="A4",
                         margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
                         print_background=True)
            except Error as error:
                if "Protocol error (IO.read): Read failed" not in str(error):
                    raise
                # Seatbelt can prevent reading Chromium's PDF stream. Request the
                # same A4 print inline, with Playwright's PDF defaults.
                session = page.context.new_cdp_session(page)
                inches_per_mm = 3.78 / 96
                result = session.send("Page.printToPDF", {
                    "transferMode": "ReturnAsBase64", "printBackground": True,
                    "paperWidth": 8.27, "paperHeight": 11.7,
                    "marginTop": 16 * inches_per_mm, "marginBottom": 16 * inches_per_mm,
                    "marginLeft": 14 * inches_per_mm, "marginRight": 14 * inches_per_mm,
                    "generateTaggedPDF": False, "generateDocumentOutline": False,
                })
                out.write_bytes(b64decode(result["data"]))
        else:  # png 长图
            page.screenshot(path=str(out), type="png", full_page=True)
        b.close()
    return out.is_file() and out.stat().st_size > 0


def cmd_convert(a) -> int:
    src = Path(a.input).expanduser()
    out = Path(a.output).expanduser().absolute()
    if not src.is_file():
        _die(f"输入不存在：{src}")
    fmt = a.format or out.suffix.lower().lstrip(".")
    if fmt not in ("html", "pdf", "png"):
        _die(f"不支持的输出格式：{fmt}（支持 html/pdf/png）")
    if a.width <= 0 or a.page_width <= 0:
        _die("页面宽度必须为正数")

    try:
        if out.is_symlink() or (out.exists() and (not out.is_file() or out.samefile(src))):
            _die("请另选输出路径，已保留原件")
        md_text = src.read_text(encoding="utf-8")
        first = md_text.strip().splitlines()[0].lstrip("# ").strip() if md_text.strip() else ""
        title = a.title or (first if first and not first.startswith(("!", "<")) else src.stem)
        html = md_to_html(md_text, title, a.width if fmt == "png" else a.page_width,
                          root=src.parent)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as td:
            pending = Path(td) / ("export." + fmt)
            if fmt == "html":
                pending.write_text(html, encoding="utf-8")
            elif not _render(html, pending, fmt, a.width):
                _die(f"{fmt} 渲染失败")
            try:
                os.link(pending, out)
            except FileExistsError:
                if out.is_symlink() or not filecmp.cmp(pending, out, shallow=False):
                    _die("同名文件内容不同，已保留原件，请另选输出文件名")
                print("已复用相同内容的原件")
    except (OSError, ValueError, RuntimeError) as error:
        _die(str(error))
    print(f"✅ {out} ({out.stat().st_size/1024:.0f} KB) {fmt.upper()}")
    return 0


def cmd_selftest(_a) -> int:
    print("doc_convert 自检 ...", file=sys.stderr)
    sample = ("# 标题\n\n正文段落，含**加粗**与`代码`。\n\n"
              "## 小节\n- 列表项 1\n- 列表项 2\n\n"
              "| 平台 | 字数 |\n|---|---|\n| 小红书 | 1000 |\n| 微博 | 2000 |\n\n"
              "```python\nprint('hi')\n```\n")
    # MD → HTML
    html = md_to_html(sample, "测试", 800)
    assert "<h1" in html and "<table>" in html, "MD 未正确转 HTML（缺标题/表格）"
    assert "<strong>" in html and "<code>" in html, "加粗/代码未渲染"
    assert "PingFang" in html, "CJK 字体样式缺失"

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "a.md"
        src.write_text(sample, encoding="utf-8")
        # HTML
        h = Path(td) / "o.html"
        cmd_convert(argparse.Namespace(input=str(src), output=str(h), format=None,
                                       title=None, width=800, page_width=760))
        assert h.is_file()
        # PDF
        pdf = Path(td) / "o.pdf"
        cmd_convert(argparse.Namespace(input=str(src), output=str(pdf), format=None,
                                       title=None, width=800, page_width=760))
        assert pdf.is_file() and pdf.stat().st_size > 1000, "PDF 未生成"
        # PNG 长图
        png = Path(td) / "o.png"
        cmd_convert(argparse.Namespace(input=str(src), output=str(png), format=None,
                                       title=None, width=800, page_width=760))
        assert png.is_file() and png.stat().st_size > 1000, "PNG 未生成"
    print("✅ selftest 通过（MD→HTML/PDF/PNG，表格/代码/加粗/CJK）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Markdown → HTML/PDF/长图 PNG（python-markdown + Chromium）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("convert", help="转换 Markdown")
    p.add_argument("-i", "--input", required=True, help="Markdown 文件")
    p.add_argument("-o", "--output", required=True, help="输出（.html/.pdf/.png）")
    p.add_argument("--format", choices=["html", "pdf", "png"], help="默认按输出后缀")
    p.add_argument("--title", help="文档标题（默认取首行）")
    p.add_argument("--width", type=int, default=800, help="PNG 长图宽度像素（默认 800）")
    p.add_argument("--page-width", type=int, default=760, help="HTML/PDF 正文最大宽度（默认 760）")
    p.set_defaults(func=cmd_convert)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
