#!/usr/bin/env python3
"""Self-contained horizontal step-flow infographic.

Renders a local HTML file and screenshots it with Playwright. No CDN or network
dependency, so PNG export works when the AntV runtime is unreachable.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path


def _parse_step(raw: str) -> dict:
    parts = [p.strip() for p in raw.split("|", 2)]
    if len(parts) != 3:
        raise ValueError("步骤格式应为 编号|标题|说明")
    return {"num": parts[0], "title": parts[1], "desc": parts[2]}


def _render_html(title: str, steps: list[dict]) -> str:
    cards = []
    for s in steps:
        cards.append(f"""<div class="step">
      <div class="num">{html.escape(s["num"])}</div>
      <div class="body"><h2>{html.escape(s["title"])}</h2><p>{html.escape(s["desc"])}</p></div>
    </div>""")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin:0; min-height:100vh; background:#f7f4ee; overflow-wrap:anywhere;
         font-family:"PingFang SC","Noto Sans CJK SC",sans-serif; color:#24312b;
         display:flex; flex-direction:column; justify-content:center; padding:clamp(20px,5vw,72px); }}
  h1 {{ font-size:clamp(28px,4vw,48px); margin:0 0 1em; letter-spacing:1px; }}
  .flow {{ display:flex; flex-wrap:wrap; gap:20px; }}
  .step {{ flex:1 1 268px; min-width:0; background:#fff; border:1px solid #d9d2c3;
          border-radius:20px; padding:26px; box-shadow:0 8px 24px rgba(36,49,43,.06); }}
  .num {{ display:inline-block; min-width:42px; padding:0 8px; line-height:42px;
         border-radius:24px; text-align:center; background:#315c46; color:#fff;
         font-size:20px; font-weight:700; }}
  h2 {{ font-size:24px; margin:16px 0 8px; }}
  p {{ font-size:17px; line-height:1.65; margin:0; color:#4d5a53; }}
</style></head><body>
  <h1>{html.escape(title)}</h1>
  <div class="flow">{"".join(cards)}</div>
</body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", help="流程标题，也可通过 JSON 提供")
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--step", action="append", help="编号|标题|说明，可重复")
    source.add_argument(
        "--steps-json", help="JSON 文件：[{num,title,desc}] 或 {title,steps}"
    )
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    a = ap.parse_args()

    if a.width <= 0 or a.height <= 0:
        ap.error("画布宽高必须为正数")
    title = a.title
    try:
        if a.steps_json:
            data = json.loads(Path(a.steps_json).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                title = title or data.get("title")
                steps = data.get("steps")
            else:
                steps = data
        else:
            steps = [_parse_step(s) for s in a.step]
    except (OSError, ValueError) as exc:
        ap.error(f"无法读取流程步骤：{exc}")
    if not isinstance(title, str) or not title.strip():
        ap.error("请通过 --title 或 JSON 的 title 提供流程标题")
    if not isinstance(steps, list) or not steps:
        ap.error("步骤必须是非空列表")
    for index, step in enumerate(steps, 1):
        if (
            not isinstance(step, dict)
            or type(step.get("num")) not in (int, str)
            or not str(step["num"]).strip()
            or not isinstance(step.get("title"), str)
            or not step["title"].strip()
            or not isinstance(step.get("desc"), str)
        ):
            ap.error(f"第 {index} 个步骤请提供编号 num、标题 title 和文字说明 desc")
        step["num"] = str(step["num"]).strip()

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html_path = out / "infographic.html"
    html_path.write_text(_render_html(title, steps), encoding="utf-8")

    from playwright.sync_api import sync_playwright

    png = out / "infographic.png"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": a.width, "height": a.height}, device_scale_factor=2
        )
        page.goto(html_path.resolve().as_uri(), wait_until="load")
        page.wait_for_timeout(300)
        page.screenshot(path=str(png), full_page=True)
        browser.close()
    print(f"saved {png} ({png.stat().st_size} bytes) and {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
