#!/usr/bin/env python3
"""Render a sourced, two-plan comparison locally. The browser never fetches the source."""

from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from skills.shared.scripts.offline_graphic import render_png  # noqa: E402

WIDTH = 375
SCALE = 3

STYLE = """
* { box-sizing: border-box }
body { margin: 0; color: #202f2b; background: #fcf5e8; font-family: "PingFang SC",
  "Noto Sans CJK SC", "Microsoft YaHei", sans-serif; font-variant-numeric: tabular-nums }
main { max-width: 460px; margin: auto; padding: 5vw 4vw 4.6vw; overflow-wrap: anywhere }
header { display: flex; align-items: center; gap: 12px; color: #175345;
  font: 600 min(4vw,18px)/1.25 Arial, sans-serif; letter-spacing: .035em }
header::after { content: ""; flex: 1; border-bottom: 1px solid #a4b3a4 }
h1 { color: #143d34; font-size: min(5.55vw,25px); line-height: 1.35; font-weight: 650;
  margin: .35em 0 .85em; text-wrap: balance }
table { table-layout: fixed; border-collapse: collapse; width: 100%;
  font-size: min(4.3vw,19px); line-height: 1.4; text-align: center }
th,td { padding: .67em .17em; font-weight: 450; border-bottom: 1px solid #dcd8c8 }
th:first-child { width: 26%; text-align: left; padding-left: .35em }
thead th { color: #163d33; background: #eee5d3; font-weight: 600; padding-block: .6em }
thead th:nth-child(2) { color: #fffdf5; background: #145343; border-color: #145343 }
tbody th { font-size: .94em; color: #50584e; white-space: normal }
td:nth-child(2) { background: #e4eee3; color: #0e4c3b; font-weight: 600 }
footer { margin-top: 1.2em; font-size: min(3.65vw,16px); color: #515a50; line-height: 1.6 }
footer div { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 0 .5em }
@media (min-width: 460px) { main { padding: 23px 18px 21px } }
"""


def text(value, name, limit=48):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError(f"请填写{name}，最多 {limit} 个可见字符")
    return value.strip()


def pair(value, name):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{name}需要两栏内容")
    values = [text(v, name, 24) for v in value]
    if any(not any(c.isalnum() for c in v) or v in {"待补", "待核", "未知"} for v in values):
        raise ValueError(f"{name}需要两栏已确认的内容")
    return values


def validate_cell(value, unit):
    if unit == "文本":
        if not re.search(r"\d", value):
            return
    elif re.fullmatch(r"(?:[A-Za-z一-龥]+(?:/[A-Za-z一-龥]+)?|%)", unit):
        number = r"(?:每天|每日|每周|每月|每年|每次|最近|单次)?(?:最多|最少|最长|最短|约)?\s*[0-9]+(?:\.[0-9]+)?\s*"
        if re.fullmatch(number + re.escape(unit), value):
            return
        if value == "不限时" and unit in {"秒", "分钟", "小时", "天"}:
            return
        if value == "不限次" and unit == "次":
            return
        if value == "免费" and re.match(r"(?:元|美元|人民币|港元|欧元|USD|CNY)(?:/|$)", unit):
            return
    raise ValueError("两栏数字须带相同单位，纯文字项目请用“文本”")


def render_html(data):
    if not isinstance(data, dict) or not isinstance(data.get("source"), dict):
        raise ValueError("请提供对照数据及来源")
    title = escape(text(data.get("title"), "标题"))
    subtitle = escape(text(data.get("subtitle"), "副标题"))
    source = data["source"]
    name = escape(text(source.get("name"), "来源名称"))
    link = text(source.get("url"), "来源网址", 2048)
    try:
        url = urlsplit(link)
        host = url.hostname or ""
        if (
            url.scheme != "https"
            or "." not in host
            or url.port == 0
            or any(
                not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
                for label in host.split(".")
            )
            or url.username is not None
            or re.search(r"[\s\\]", link)
        ):
            raise ValueError
    except ValueError:
        raise ValueError("请填写公开来源的 HTTPS 网址") from None
    try:
        revised, checked = (date.fromisoformat(source[key]) for key in ("revised", "checked"))
        if source["revised"] != revised.isoformat() or source["checked"] != checked.isoformat():
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise ValueError("修订和查看日期须为有效日期 YYYY-MM-DD") from None
    if revised > checked:
        raise ValueError("查看日期不能早于修订日期")
    left, right = pair(data.get("columns"), "方案名")
    if left == right:
        raise ValueError("请区分两种方案的名称")
    rows = data.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        raise ValueError("每图请列出 1 至 12 个对照项目")
    items = []
    labels = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("每项请提供名称、单位和两栏内容")
        label = text(row.get("label"), "项目名", 12)
        if label in labels:
            raise ValueError("对照项目名不能重复")
        labels.add(label)
        unit = text(row.get("unit"), "单位", 12)
        values = pair(row.get("values"), label)
        for value in values:
            validate_cell(value, unit)
        if unit != "文本":
            periods = {v[:2].replace("每日", "每天") for v in values if re.match(r"每[天日周月年次]", v)}
            if len(periods) > 1 or (periods and "/" in unit):
                raise ValueError("请统一两栏的计量周期")
        cells = "".join(f"<td>{escape(value)}</td>" for value in values)
        items.append(f'<tr><th scope="row">{escape(label)}</th>{cells}</tr>')

    if "table" in source:
        from easel.infographic_evidence import compare_table

        compare_table(data, source["table"])

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title}</title><style>{STYLE}</style></head>
<body><main><header>{subtitle}</header><h1 id="title">{title}</h1>
<table aria-labelledby="title">
<thead><tr><th scope="col">项目</th><th scope="col">{escape(left)}</th><th scope="col">{escape(right)}</th></tr></thead>
<tbody>{"".join(items)}</tbody></table>
<footer><div><span>据 <cite data-source="{escape(link)}" style="font-style:normal">{name}</cite> 整理</span><span>非官方截图</span></div>
<div><span>修订 {revised}</span><span>查看 {checked}</span></div></footer>
</main></body></html>"""


def main():
    parser = argparse.ArgumentParser(description="将已核对的两栏权益或价格数据制成手机对照图")
    parser.add_argument("--data", type=Path, required=True, help="对照数据 JSON")
    parser.add_argument("--output", type=Path, required=True, help="成图 PNG 文件")
    parser.add_argument("--records-dir", type=Path, help="保存自包含 HTML 和核对记录，默认与 PNG 同目录")
    args = parser.parse_args()
    output = args.output
    records = args.records_dir or output.parent
    if output.suffix.lower() != ".png":
        parser.error("请指定 .png 格式的输出文件")
    try:
        raw = args.data.read_bytes()
        data = json.loads(raw)
        document = render_html(data)
        image = render_png(document, selector="main", widths=(320, WIDTH), scale=SCALE)
        evidence = {
            "source": {k: data["source"][k] for k in ("name", "url", "revised", "checked")},
            "rows": len(data["rows"]),
            "table": {k: data[k] for k in ("title", "subtitle", "columns", "rows")},
            "widths": [320, WIDTH],
            "scale": SCALE,
            "inputSha256": sha256(raw).hexdigest(),
            "htmlSha256": sha256(document.encode()).hexdigest(),
            "pngSha256": sha256(image).hexdigest(),
        }
        artifacts = {
            records / (output.stem + ".html"): document.encode(),
            records / (output.stem + "-制图记录.json"): json.dumps(
                evidence, ensure_ascii=False, indent=2
            ).encode(),
            output: image,
        }
        for path, blob in artifacts.items():
            if path.is_symlink() or (path.exists() and path.read_bytes() != blob):
                raise ValueError(f"已有不同内容的 {path.name}，请换用新文件名")
        for path, blob in artifacts.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                with path.open("xb") as file:
                    file.write(blob)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"已输出 {output.name}，共 {len(data['rows'])} 项")


if __name__ == "__main__":
    main()
