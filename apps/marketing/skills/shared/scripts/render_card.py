#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""render_card.py — HTML → 图片 的确定性渲染（playwright + chromium）。

所有"HTML 单图 → 截图"类 SKILL（card-quote / card-xiaohongshu / poster-hero /
comparison-card 等）共用此脚本，避免每次现场即兴起 headless 浏览器导致慢/卡/超时。

依赖：Playwright、Chromium 和 Pillow。默认离线且禁用页面脚本。
本机可信动态模板可显式传 --allow-scripts，已获授权的外部素材可传 --allow-network。

用法：
    # 截取单个元素
    render_card.py --html card.html --out card.png --selector ".card"

    # 整页截图（竖版海报常用）
    render_card.py --html poster.html --out poster.png --full-page --width 1080 --height 1920

    # 一个 HTML 里多张卡片，批量导出（selector 命中多个元素，逐个存 <out前缀>_1.png ...）
    render_card.py --html cards.html --out-dir ./out --all ".card" --prefix card

    # 自检（不需要 HTML，验证浏览器可用）
    render_card.py --selftest
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

_LAUNCH_ARGS = [
    "--font-render-hinting=none",
    "--disable-dev-shm-usage",
]


def _env_proxy() -> str | None:
    """从环境变量取外网代理（CDN/Google Fonts 需要）。"""
    for k in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY"):
        v = os.environ.get(k)
        if v:
            return v
    return None


def _pixel_size(path: Path) -> str:
    try:
        from PIL import Image
        with Image.open(path) as image:
            return f"{image.width}x{image.height}"
    except Exception:  # noqa: BLE001
        return "尺寸未知"


def _crop_to_width(path: Path, target_width: int) -> None:
    """Keep a full-page capture at the requested card width when decorations overflow."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            if image.width <= target_width:
                return
            cropped = image.crop((0, 0, target_width, image.height))
            cropped.save(path)
    except Exception:  # noqa: BLE001
        return


def _publish_cards(staged):
    """Publish only a fully rendered set. A concurrent writer keeps their own file."""
    linked = []
    try:
        for temporary, target in staged:
            os.link(temporary, target)
            linked.append((temporary, target))
    except OSError:
        for temporary, target in linked:
            if not target.is_symlink() and target.is_file() and target.samefile(temporary):
                target.unlink()
        raise


async def _capture_cards(page, args):
    from PIL import Image

    if args.all:
        if not args.prefix or any(c in args.prefix for c in "/\\"):
            raise ValueError("文件名前缀不能包含目录")
        elements = await page.query_selector_all(args.all)
        if not elements:
            raise ValueError(f"selector 未命中：{args.all}")
        directory = Path(args.out_dir or ".").expanduser().absolute()
        targets = [directory / f"{args.prefix}_{i}.{args.format}" for i in range(1, len(elements) + 1)]
    else:
        if not args.out:
            raise ValueError("需要 --out 或 --all 与 --out-dir")
        targets = [Path(args.out).expanduser().absolute()]
        directory = targets[0].parent
        elements = [page]
        if args.selector and not args.full_page:
            el = await page.query_selector(args.selector)
            if el is None:
                raise ValueError(f"selector 未命中：{args.selector}")
            elements = [el]

    for target in targets:
        if target.exists() or target.is_symlink():
            raise ValueError(f"已保留原件，请另选输出位置：{target.name}")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        staged = []
        for el, target in zip(elements, targets, strict=True):
            pending = Path(temp) / target.name
            options = {"path": str(pending), "type": args.format}
            if args.format == "jpeg":
                options["quality"] = args.quality
            if el is page and args.full_page:
                await page.screenshot(**options, full_page=True)
                _crop_to_width(pending, args.width * args.scale)
            else:
                if el is not page and not await el.is_visible():
                    raise ValueError(f"目标不可见，整批未保存：{target.name}")
                await el.screenshot(**options)
            with Image.open(pending) as image:
                image.load()
                if image.format.lower() != args.format:
                    raise ValueError(f"图片格式异常：{target.name}")
            staged.append((pending, target))
        _publish_cards(staged)
    return targets


async def _render(args) -> int:
    try:
        from playwright.async_api import Error, async_playwright
        from easel.browser_runtime import launch_fresh
    except ImportError:
        print("ERROR: 未安装 playwright，请检查本机环境", file=sys.stderr)
        return 3
    html_path = Path(args.html).expanduser().resolve()
    if not html_path.is_file():
        print(f"ERROR: HTML 文件不存在: {html_path}", file=sys.stderr)
        return 2
    offline = getattr(args, "offline", True)
    launch_kwargs = {"args": _LAUNCH_ARGS}
    if not offline:
        proxy = args.proxy or _env_proxy()
        if proxy:
            launch_kwargs["proxy"] = {"server": proxy}
    async with async_playwright() as p:
        try:
            browser = await launch_fresh(p.chromium, render=True, **launch_kwargs)
        except (OSError, Error):
            print("ERROR: 无法启动浏览器，请在环境安装中检查 Playwright Chromium", file=sys.stderr)
            return 3
        try:
            page = await browser.new_page(
                viewport={"width": args.width, "height": args.height},
                device_scale_factor=args.scale,
                offline=offline,
                java_script_enabled=getattr(args, "allow_scripts", False),
                service_workers="block",
            )
            if offline:

                async def block_network(route):
                    await route.abort()

                await page.route("https://**/*", block_network)
                await page.route("http://**/*", block_network)
            await page.goto(html_path.as_uri(), wait_until="load", timeout=args.nav_timeout)
            await page.evaluate("document.fonts && document.fonts.ready")
            await page.wait_for_timeout(args.wait)
            if not await page.evaluate(
                "Array.from(document.images).every(i=>i.complete && i.naturalWidth)"
            ):
                raise ValueError("卡片存在未加载的图片，请核对本地素材或网络授权")
            saved = await _capture_cards(page, args)
        except (Error, OSError, ValueError) as error:
            print(f"ERROR: 渲染未完成：{error}", file=sys.stderr)
            return 2
        finally:
            await browser.close()
    for path in saved:
        print(f"✅ {path} ({path.stat().st_size / 1024:.0f} KB) {_pixel_size(path)}")
    print(f"共渲染 {len(saved)} 张")
    return 0


async def _selftest() -> int:
    """渲染一张最小卡片验证浏览器链路可用。"""
    html = (
        "<html><head><meta charset='utf-8'><style>"
        ".card{width:400px;height:225px;display:flex;align-items:center;"
        "justify-content:center;background:#1a1a2e;color:#fff;"
        "font:600 28px sans-serif;}</style></head>"
        "<body><div class='card'>Easel 渲染自检 OK</div></body></html>"
    )
    with tempfile.TemporaryDirectory() as d:
        hp = Path(d) / "t.html"
        hp.write_text(html, encoding="utf-8")
        op = Path(d) / "t.png"
        ns = argparse.Namespace(
            html=str(hp), out=str(op), out_dir=None, selector=".card", all=None,
            prefix="card", full_page=False, width=400, height=225, scale=2,
            format="png", quality=90, wait=300, nav_timeout=20000, proxy=None,
        )
        rc = await _render(ns)
        if rc == 0 and op.is_file() and op.stat().st_size > 0:
            print("[PASS] 渲染链路正常")
            return 0
        print("[FAIL] 渲染自检失败", file=sys.stderr)
        return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="HTML → 图片 确定性渲染（playwright）")
    ap.add_argument("--html", help="输入 HTML 文件路径")
    ap.add_argument("--out", help="输出图片路径（单图模式）")
    ap.add_argument("--out-dir", help="输出目录（--all 批量模式）")
    ap.add_argument("--selector", help="要截取的元素 CSS selector（单图）")
    ap.add_argument("--all", help="批量截取命中该 selector 的所有元素")
    ap.add_argument("--prefix", default="card", help="批量模式文件名前缀（默认 card）")
    ap.add_argument("--full-page", action="store_true", help="整页截图")
    ap.add_argument("--width", type=int, default=1080, help="视口宽（默认 1080）")
    ap.add_argument("--height", type=int, default=1440, help="视口高（默认 1440）")
    ap.add_argument("--scale", type=int, default=1, help="设备像素比（默认 1；需要 2 倍清晰度时显式传 2）")
    ap.add_argument("--format", choices=["png", "jpeg"], help="按单图扩展名选择，默认 PNG")
    ap.add_argument("--quality", type=int, default=90, help="jpeg 质量 1-100（默认 90）")
    ap.add_argument("--wait", type=int, default=1200, help="渲染等待毫秒（默认 1200，等字体）")
    ap.add_argument("--nav-timeout", type=int, default=20000, help="页面加载超时毫秒（默认 20000，超时停止）")
    network = ap.add_mutually_exclusive_group()
    network.add_argument("--offline", dest="offline",action="store_true",default=True,help="仅使用本地资源（默认）")
    network.add_argument("--allow-network",dest="offline",action="store_false",help="仅在获准加载外部素材时启用")
    ap.add_argument("--allow-scripts",action="store_true",help="仅在渲染可信动态模板时启用页面脚本")
    ap.add_argument("--proxy", help="仅 --allow-network 时使用的外网代理，默认读 https_proxy/http_proxy")
    ap.add_argument("--selftest", action="store_true", help="运行渲染自检")
    args = ap.parse_args()

    if args.selftest:
        return asyncio.run(_selftest())
    if not args.html:
        ap.error("需要 --html（或 --selftest）")
    suffix = Path(args.out).suffix.lower() if args.out and not args.all else ""
    inferred = {".png": "png", ".jpeg": "jpeg", ".jpg": "jpeg"}.get(suffix)
    if args.format and inferred and args.format != inferred:
        ap.error("--format 与输出扩展名不一致")
    args.format = args.format or inferred or "png"
    return asyncio.run(_render(args))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    sys.exit(main())
