#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""remove_bg.py — 图片去背景 / 抠图（rembg）的确定性封装。

"图片去背景 / 抠图换背景"类 SKILL（remove-bg）共用此脚本。用 rembg（u2net 系列模型）
把主体从背景中抠出，输出透明 PNG，或直接换成纯色 / 图片背景。

与 green-screen（chromakey）的区别：green-screen 处理绿幕**视频**（按颜色抠）；本脚本处理
**图片**且无需绿幕（AI 语义分割）。与 image-editing 的区别：那个做缩放/裁切/水印等常规处理，
本脚本专做去背景。

依赖：rembg + onnxruntime + Pillow。首次运行下载模型（~170MB），需外网代理（自动注入）。

子命令：
    remove    去背景（输出透明 PNG / 换纯色 / 换图片背景）
    check     检查依赖与模型可用性
    selftest  自检

用法举例：
    remove_bg.py remove -i product.jpg -o cutout.png                 # 透明背景
    remove_bg.py remove -i person.jpg -o out.jpg --bg-color white    # 白底（电商主图）
    remove_bg.py remove -i person.jpg -o out.png --bg-image scene.jpg # 换场景背景
    remove_bg.py check
    remove_bg.py selftest
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_DEFAULT_PROXY = os.environ.get("EASEL_PROXY", "")  # lab 在 .env 设 EASEL_PROXY；不设则不走代理
_MODELS = ["u2net", "u2netp", "u2net_human_seg", "isnet-general-use", "silueta"]


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _require(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        _die(f"输入文件不存在: {p}", 2)
    return p


def _prep_out(path: str) -> Path:
    p = Path(path).expanduser().resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _ensure_proxy() -> None:
    has = any(os.environ.get(k) for k in
              ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY"))
    if not has and _DEFAULT_PROXY:
        os.environ["https_proxy"] = _DEFAULT_PROXY
        os.environ["http_proxy"] = _DEFAULT_PROXY
        print("[remove-bg] 已使用项目配置的代理下载模型。", file=sys.stderr)


def _done(out: Path, extra: str = "") -> None:
    kb = out.stat().st_size / 1024 if out.is_file() else 0
    print(f"✅ {out} ({kb:.0f} KB){(' ' + extra) if extra else ''}")


def _require_rembg():
    project = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[3])
    # pymatting compiles cached Numba functions on import.
    os.environ.setdefault("NUMBA_CACHE_DIR", str(project.resolve() / ".numba-cache"))
    try:
        import rembg
    except ModuleNotFoundError as error:
        if error.name in {"rembg", "onnxruntime"}:
            _die("未安装本地抠图组件，请检查 SuperMarketing 的安装。", 3)
        _die("本地抠图组件的依赖不完整，请检查 SuperMarketing 的安装。", 3)
    except (Exception, SystemExit) as error:  # noqa: BLE001
        _die(f"本地抠图组件初始化失败（{type(error).__name__}），请检查安装和缓存目录。", 3)
    return rembg


def _require_pillow():
    try:
        from PIL import Image
    except (Exception, SystemExit) as e:  # noqa: BLE001
        _die(f"未安装或无法加载 Pillow：{e}\n  pip install Pillow", 3)
    return Image


def _load_session(model: str):
    _ensure_proxy()
    rembg = _require_rembg()
    try:
        return rembg.new_session(model)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        _die(f"无法加载抠图模型 {model}（{type(e).__name__}），请检查本地模型或下载连接。", 3)


def cmd_remove(a) -> int:
    if a.bg_color and a.bg_image:
        _die("--bg-color 与 --bg-image 二选一。", 2)
    src = _require(a.input)
    out = _prep_out(a.output)
    if out.exists() and src.samefile(out):
        _die("输入和输出不能是同一个文件。", 2)
    background = _require(a.bg_image) if a.bg_image else None
    if background and out.exists() and background.samefile(out):
        _die("抠图输出不能覆盖背景原件，请另选输出路径。", 2)
    rembg = _require_rembg()
    Image = _require_pillow()

    session = _load_session(a.model)
    with Image.open(src) as im:
        im = im.convert("RGBA")
        cut = rembg.remove(im, session=session,
                           alpha_matting=a.alpha_matting,
                           post_process_mask=True)  # RGBA

    if a.bg_color:
        color = a.bg_color
        if len(color) == 8 and color.lower().startswith("0x"):
            color = "#" + color[2:]
        bg = Image.new("RGBA", cut.size, color)
        bg.alpha_composite(cut)
        result = bg.convert("RGB")
    elif background:
        with Image.open(background) as scene:
            bgi = scene.convert("RGBA")
        # 背景等比覆盖裁切到主体尺寸
        tw, th = cut.size
        bw, bh = bgi.size
        scale = max(tw / bw, th / bh)
        bgi = bgi.resize((max(1, int(bw * scale)), max(1, int(bh * scale))))
        left = (bgi.size[0] - tw) // 2
        top = (bgi.size[1] - th) // 2
        bgi = bgi.crop((left, top, left + tw, top + th))
        bgi.alpha_composite(cut)
        result = bgi.convert("RGB") if out.suffix.lower() in (".jpg", ".jpeg") else bgi
    else:
        result = cut  # 透明 PNG
        if out.suffix.lower() in (".jpg", ".jpeg"):
            print("  (jpg 不支持透明，自动改用白底；要透明请输出 .png)", file=sys.stderr)
            bg = Image.new("RGBA", cut.size, "white")
            bg.alpha_composite(cut)
            result = bg.convert("RGB")

    result.save(out)
    if a.bg_color:
        bg_desc = f"纯色 {a.bg_color}"
    elif background:
        bg_desc = f"背景图 {background.name}"
    else:
        bg_desc = "白底" if out.suffix.lower() in (".jpg", ".jpeg") else "透明背景"
    _done(out, f"({a.model} → {bg_desc})")
    return 0


def cmd_check(a) -> int:
    ok = True
    try:
        rembg = _require_rembg()
        print(f"✅ rembg {getattr(rembg, '__version__', '?')}")
    except SystemExit:
        print("❌ 本地抠图组件不可用")
        ok = False
    try:
        import onnxruntime  # noqa
        print(f"✅ onnxruntime {onnxruntime.__version__}")
    except (Exception, SystemExit) as e:  # noqa: BLE001
        print(f"❌ onnxruntime 未安装或无法加载：{e}")
        ok = False
    try:
        _require_pillow()
        print("✅ Pillow")
    except SystemExit:
        print("❌ Pillow 未安装或无法加载（pip install Pillow）")
        ok = False
    print(f"可用模型：{', '.join(_MODELS)}（默认 u2net）")
    print("模型可复用 ~/.u2net/ 中的历史缓存，缺失时按 rembg 的当前配置下载。")
    return 0 if ok else 3


def cmd_selftest(args) -> int:
    print("remove_bg 自检 ...", file=sys.stderr)
    Image = _require_pillow()
    import tempfile
    with tempfile.TemporaryDirectory() as td_:
        d = Path(td_)
        # 造一张：白底中心一个红圆（主体）
        src = d / "src.png"
        im = Image.new("RGB", (256, 256), "white")
        try:
            from PIL import ImageDraw
        except (Exception, SystemExit) as e:  # noqa: BLE001
            _die(f"未安装或无法加载 Pillow：{e}\n  pip install Pillow", 3)
        ImageDraw.Draw(im).ellipse((64, 64, 192, 192), fill=(220, 30, 30))
        im.save(src)

        out = d / "cut.png"
        ns = argparse.Namespace(input=str(src), output=str(out), model=args.model,
                                bg_color=None, bg_image=None, alpha_matting=False)
        cmd_remove(ns)
        res = Image.open(out).convert("RGBA")
        assert res.size == (256, 256), "输出尺寸不对"
        # 应存在透明像素（背景被抠掉）
        alphas = res.getchannel("A").getextrema()
        assert alphas[0] < 250, f"未产生透明区域（alpha min={alphas[0]}），抠图可能未生效"

        # 换白底
        out2 = d / "white.jpg"
        ns2 = argparse.Namespace(input=str(src), output=str(out2), model=args.model,
                                 bg_color="white", bg_image=None, alpha_matting=False)
        cmd_remove(ns2)
        assert out2.is_file(), "换纯色背景失败"

    print("✅ selftest 全部通过（去背景透明 + 换纯色背景）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="图片去背景 / 抠图（rembg，语义分割，无需绿幕）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("remove", help="去背景")
    p.add_argument("-i", "--input", required=True, help="输入图片")
    p.add_argument("-o", "--output", required=True, help="输出（透明背景用 .png）")
    p.add_argument("--model", default="u2net", choices=_MODELS,
                   help="模型：u2net(默认,通用) / u2netp(轻量快) / u2net_human_seg(人像) / "
                        "isnet-general-use(精细) / silueta")
    p.add_argument("--bg-color", help="换纯色背景，如 white / 0xffffff（电商白底常用）")
    p.add_argument("--bg-image", help="换图片背景（等比覆盖裁切到主体尺寸）")
    p.add_argument("--alpha-matting", action="store_true",
                   help="开启 alpha matting（边缘更细腻但更慢，适合毛发）")
    p.set_defaults(func=cmd_remove)

    sub.add_parser("check", help="检查依赖与模型").set_defaults(func=cmd_check)
    test = sub.add_parser("selftest", help="自检")
    test.add_argument("--model", choices=_MODELS, default="u2netp", help="优先指定本机已缓存的模型")
    test.set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
