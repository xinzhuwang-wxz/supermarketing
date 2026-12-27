#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""meme_ops.py — 表情包 / Meme 生成的确定性封装（Pillow）。

"表情包 / meme"类 SKILL（meme-generator）共用此脚本。经典上下大字（白字黑边）叠在图上，
或在图上/下加纯色配文条（中文常见"当…的时候"反应图格式）。中英文均支持，自动换行与字号自适应。

依赖：Pillow。中文字体自动探测。

子命令：
    make      生成表情包
    selftest  自检

用法举例：
    meme_ops.py make -i cat.jpg -o out.jpg --top "老板说" --bottom "这个需求很简单"
    meme_ops.py make -i react.jpg -o out.jpg --layout top-bar --caption "当我周一早上打开电脑"
    meme_ops.py selftest
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_checkpoints import CheckpointError, atomic_output  # noqa: E402

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "~/Library/Fonts/NotoSansCJKsc-Bold.otf",
    "~/Library/Fonts/NotoSansCJKsc-Regular.otf",
    "/Library/Fonts/NotoSansCJKsc-Bold.otf",
    "/Library/Fonts/NotoSansCJKsc-Regular.otf",
    Path(__file__).resolve().parents[2]
    / "builtin/video-production/vendor/video-pipeline-sdk/assets/fonts/MaShanZheng-Regular.ttf",
]


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _require(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        _die(f"输入文件不存在: {p}", 2)
    return p


def _prep_out(path: str) -> Path:
    p = Path(path).expanduser().absolute()
    if p.exists() or p.is_symlink():
        _die(f"输出已存在，原件及手改文件已保留，请换新文件名：{p}", 2)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _find_font(explicit=None) -> str:
    if explicit:
        if not Path(explicit).is_file():
            _die(f"字体不存在: {explicit}", 2)
        return explicit
    for f in _FONT_CANDIDATES:
        font = Path(f).expanduser()
        if font.is_file():
            return str(font)
    _die("未找到字体，请用 --font 指定 .ttf/.ttc。", 2)
    return ""


def _done(out: Path, extra: str = "") -> None:
    kb = out.stat().st_size / 1024 if out.is_file() else 0
    print(f"✅ {out} ({kb:.0f} KB){(' ' + extra) if extra else ''}")



def _require_pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except (Exception, SystemExit) as e:  # noqa: BLE001
        _die(f"未安装或无法加载 Pillow：{e}\n  pip install Pillow", 3)
    return Image, ImageDraw, ImageFont

def _wrap_line(draw, text, font, max_w):
    """按最大宽度换行，为长单词补充字符断点。"""
    text = text.strip()
    if not text:
        return []
    lines, cur = [], ""
    # 以空格分词但保留中文逐字
    tokens = []
    buf = ""
    for ch in text:
        if ch == " ":
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(" ")
        elif ord(ch) > 0x2E7F:  # CJK 及全角 → 单字成 token
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        else:
            buf += ch
    if buf:
        tokens.append(buf)
    for tk in tokens:
        if draw.textlength(tk, font=font) > max_w and len(tk) > 1:
            if cur.strip():
                lines.append(cur.rstrip())
            cur = ""
            for ch in tk:
                if cur and draw.textlength(cur + ch, font=font) > max_w:
                    lines.append(cur)
                    cur = ch
                else:
                    cur += ch
            continue
        trial = cur + tk
        w = draw.textlength(trial, font=font)
        if w <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur.rstrip())
            cur = tk.lstrip() if tk != " " else ""
    if cur.strip():
        lines.append(cur.rstrip())
    return lines


_NO_LINE_START = "，。、；：？！）》」』】〕〉”’…—"
_NO_LINE_END = "（《「『【〔〈“‘"


def _fix_punctuation(lines):
    """按中文行首/行尾禁则移动标点，避免逗号句号落到下一行行首。"""
    for i in range(1, len(lines)):
        while lines[i] and lines[i][0] in _NO_LINE_START:
            lines[i - 1] += lines[i][0]
            lines[i] = lines[i][1:]
    for i in range(len(lines) - 1):
        while lines[i] and lines[i][-1] in _NO_LINE_END:
            lines[i + 1] = lines[i][-1] + lines[i + 1]
            lines[i] = lines[i][:-1]
    return [line for line in lines if line]


def _wrap(draw, text, font, max_w):
    return _fix_punctuation([line for paragraph in text.strip().splitlines()
                             for line in _wrap_line(draw, paragraph, font, max_w)])


def _block(draw, text, font, width, stroke):
    """Use actual ink bounds, including accents and outline, for both fitting and drawing."""
    if not text or not text.strip():
        return [], 0
    lines = _wrap(draw, text, font, width - 2 * stroke)
    runs, height = [], 0
    for line in lines:
        left, top, right, bottom = draw.textbbox((0, 0), line, font=font, stroke_width=stroke)
        if right - left > width:
            return None
        if runs:
            height += 6
        runs.append((line, (width - (right - left)) // 2 - left, height - top))
        height += bottom - top
    return runs, height


def _draw_block(draw, block, font, origin, fill, stroke=0):
    x, y = origin
    for text, dx, dy in block[0]:
        draw.text((x + dx, y + dy), text, font=font, fill=fill,
                  stroke_width=stroke, stroke_fill="black")


def cmd_make(a) -> int:
    Image, ImageDraw, ImageFont = _require_pillow()
    src = _require(a.input)
    out = _prep_out(a.output)
    if a.layout == "overlay" and not any((text or "").strip() for text in (a.top, a.bottom)):
        _die("叠字布局需要 --top 或 --bottom，请填写配文。", 2)
    font_path = _find_font(a.font)
    im = Image.open(src).convert("RGB")
    W, H = im.size
    upper = not a.no_upper

    def prep(t):
        if not t:
            return t
        return t.upper() if upper else t

    draw = ImageDraw.Draw(im)
    width = int(W * 0.92)
    left = (W - width) // 2
    pad = max(2, int(H * 0.03))
    if a.layout == "overlay":
        if a.caption:
            _die("叠字布局请仅用 --top 和 --bottom，配文条请改用 bar 布局。", 2)
        if a.stroke is not None and a.stroke < 0:
            _die("描边宽度不能为负。", 2)
        for size in range(max(20, W // 9), 13, -1):
            font = ImageFont.truetype(font_path, size)
            stroke = a.stroke if a.stroke is not None else max(2, size // 12)
            if 2 * stroke >= min(width, H):
                continue
            top = _block(draw, prep(a.top), font, width, stroke)
            bottom = _block(draw, prep(a.bottom), font, width, stroke)
            if top and bottom and top[1] + bottom[1] + 2 * pad + (6 if top[0] and bottom[0] else 0) <= H:
                break
        else:
            _die("上下叠字无法完整放入画面，请改用配文条、加高底图或拆分文字。", 2)
        _draw_block(draw, top, font, (left, pad), "white", stroke)
        _draw_block(draw, bottom, font, (left, H - bottom[1] - pad), "white", stroke)
        result = im
    else:
        captions = [t for t in (a.caption, a.top, a.bottom) if t and t.strip()]
        if len(captions) != 1:
            _die("配文条请只指定一段 --caption（或 --top/--bottom）。", 2)
        for size in range(max(20, W // 14), 13, -1):
            font = ImageFont.truetype(font_path, size)
            block = _block(draw, captions[0], font, width, 0)
            if block and (len(block[0]) <= 3 or size == 14):
                break
        else:
            _die("图片太窄，无法完整绘制配文条。", 2)
        bar_h = block[1] + 2 * pad
        bar = Image.new("RGB", (W, bar_h), a.bar_color)
        _draw_block(ImageDraw.Draw(bar), block, font, (left, pad), a.text_color)
        if a.layout == "top-bar":
            result = Image.new("RGB", (W, H + bar_h), a.bar_color)
            result.paste(bar, (0, 0))
            result.paste(im, (0, bar_h))
        else:
            result = Image.new("RGB", (W, H + bar_h), a.bar_color)
            result.paste(im, (0, 0))
            result.paste(bar, (0, H))

    with atomic_output(out, overwrite=False) as staged:
        if out.suffix.lower() in (".jpg", ".jpeg"):
            result.save(staged, quality=92)
        else:
            result.save(staged)
    _done(out, f"({a.layout} · {result.size[0]}x{result.size[1]})")
    return 0


def cmd_selftest(_a) -> int:
    print("meme_ops 自检 ...", file=sys.stderr)
    Image, _ImageDraw, _ImageFont = _require_pillow()
    import tempfile
    with tempfile.TemporaryDirectory() as td_:
        d = Path(td_)
        src = d / "base.jpg"
        Image.new("RGB", (600, 500), (90, 140, 200)).save(src)

        # 经典上下字（中英混合，测换行）
        out1 = d / "overlay.jpg"
        cmd_make(argparse.Namespace(input=str(src), output=str(out1), layout="overlay",
                                    top="老板说这个需求很简单", bottom="one more thing before friday",
                                    caption=None, font=None, stroke=None, no_upper=False,
                                    bar_color="white", text_color="black"))
        assert Image.open(out1).size == (600, 500), "overlay 尺寸应不变"

        # 顶部配文条（应变高）
        out2 = d / "topbar.jpg"
        cmd_make(argparse.Namespace(input=str(src), output=str(out2), layout="top-bar",
                                    top=None, bottom=None,
                                    caption="当我周一早上打开电脑看到一堆消息的时候",
                                    font=None, stroke=None, no_upper=False,
                                    bar_color="white", text_color="black"))
        assert Image.open(out2).size[1] > 500, "top-bar 应增加高度"

        # 底部配文条
        out3 = d / "botbar.png"
        cmd_make(argparse.Namespace(input=str(src), output=str(out3), layout="bottom-bar",
                                    top=None, bottom=None, caption="这就是生活",
                                    font=None, stroke=None, no_upper=False,
                                    bar_color="black", text_color="white"))
        assert Image.open(out3).size[1] > 500, "bottom-bar 应增加高度"

    print("✅ selftest 全部通过（overlay 上下字 + top-bar/bottom-bar 配文条）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="表情包 / Meme 生成（Pillow，上下大字 / 配文条）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("make", help="生成表情包")
    p.add_argument("-i", "--input", required=True, help="底图")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--layout", default="overlay",
                   choices=["overlay", "top-bar", "bottom-bar"],
                   help="overlay 上下字叠图(默认) / top-bar 顶部配文条 / bottom-bar 底部配文条")
    p.add_argument("--top", help="顶部文字（overlay）")
    p.add_argument("--bottom", help="底部文字（overlay）")
    p.add_argument("--caption", help="配文（bar 布局用）")
    p.add_argument("--stroke", type=int, help="描边粗细（overlay，默认按字号自适应）")
    p.add_argument("--no-upper", action="store_true", help="不把英文转大写（默认转）")
    p.add_argument("--bar-color", default="white", help="配文条底色（bar 布局，默认白）")
    p.add_argument("--text-color", default="black", help="配文条文字色（bar 布局，默认黑）")
    p.add_argument("--font", help="字体路径（默认自动探测 CJK 粗体）")
    p.set_defaults(func=cmd_make)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, CheckpointError) as exc:
        _die(f"交付失败，请检查文件和输出目录：{exc}", 2)
