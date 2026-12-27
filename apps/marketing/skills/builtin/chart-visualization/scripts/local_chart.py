#!/usr/bin/env python3
"""One fully local chart and its HTML data table. No remote rendering or scripts."""

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from html import escape
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from artifact_checkpoints import atomic_output  # noqa: E402
from offline_graphic import render_png  # noqa: E402

LABELS = {
    "zh": {
        "synthetic": "合成演练样本",
        "internal": "内部资料",
        "observed": "实测数据",
        "bar": "类别",
        "line": "时间",
        "source": "来源",
    },
    "en": {
        "synthetic": "Synthetic sample",
        "internal": "Internal data",
        "observed": "Observed data",
        "bar": "Category",
        "line": "Time",
        "source": "Source",
    },
}


def text(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 64:
        raise ValueError(f"请提供 {key} 的简短可见文字")
    return value.strip()


def stamp(value):
    if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", value):
        raise ValueError("请用 YYYY、YYYY-MM 或 YYYY-MM-DD 标明时间")
    try:
        day = date.fromisoformat(value + {4: "-01-01", 7: "-01", 10: ""}[len(value)])
    except ValueError:
        raise ValueError("请核对日期，使用有效的年月日") from None
    if len(value) == 4:
        return day.year
    if len(value) == 7:
        return day.year * 12 + day.month
    return day.toordinal()


def read_series(spec, kind):
    rows = spec.get("data")
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        raise ValueError("一张图请提供 2 至 8 项数据")
    key = "category" if kind == "bar" else "time"
    labels, values = [], []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {key, "value"}:
            raise ValueError(f"每项仅包含 {key} 和 value，分组数据请拆图")
        label = text(row, key)
        if label in labels:
            raise ValueError("类别或时间重复，请核对原始记录")
        labels.append(label)
        n = row["value"]
        if type(n) not in (int, Decimal) or not Decimal(n).is_finite():
            raise ValueError("请使用有限 JSON 数字，单位在图表中统一声明")
        value = Decimal(n)
        if value.adjusted() > 8 or value.as_tuple().exponent < -6:
            raise ValueError("数字超出图表精度，请先换算单位")
        values.append(value)
    period = text(spec, "period")
    bounds = period.split("..")
    if len(bounds) > 2 or len(bounds[0]) != len(bounds[-1]) or stamp(bounds[0]) > stamp(bounds[-1]):
        raise ValueError("请核对统计起止时间与日期精度")
    if kind == "line":
        times = [stamp(t) for t in labels]
        if (
            len({len(t) for t in labels}) != 1
            or times != sorted(times)
            or bounds != [labels[0], labels[-1]]
        ):
            raise ValueError("时间点须递增、粒度一致，且首尾与统计时段相符")
    return labels, values, " – ".join(bounds)


def ticks(values):
    """Include zero and use exact decimal steps for both signed and constant series."""
    low, high = min(min(values), 0), max(max(values), 0)
    if low == high:
        return [Decimal(0), Decimal(1)]
    span = high - low
    base = Decimal(10) ** (span / 4).adjusted()
    step = next(m * base for m in (1, 2, 5, 10) if 4 * m * base >= span)
    start = int(low // step) - int(bool(low % step))
    stop = int(high // step) + int(bool(high % step))
    return [i * step for i in range(start, stop + 1)]


def label(x, y, value, size=24, anchor="start", weight=500, color="#203849"):
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
        f'font-weight="{weight}" fill="{color}">{escape(value)}</text>'
    )


def plot(kind, labels, values):
    axis = ticks(values)

    def scaled(v):
        return float((v - axis[0]) / (axis[-1] - axis[0]))

    items = []
    for tick in axis:
        pos = scaled(tick)
        stroke = "#879aa0" if tick == 0 else "#d3dede"
        value = format(tick.normalize(), "f")
        if kind == "bar":
            x = 204 + 580 * pos
            items.append(f'<path d="M{x} 148v274" stroke="{stroke}"/>')
            items.append(label(x, 460, value, 21, "middle"))
        else:
            y = 422 - 246 * pos
            items.append(f'<path d="M142 {y}h726" stroke="{stroke}"/>')
            items.append(label(86, y + 7, value, 20, "end"))

    if kind == "bar":
        zero = 204 + 580 * scaled(0)
        gap = 274 / len(values)
        height = min(66, gap * 0.6)
        for i, (name, v) in enumerate(zip(labels, values)):
            y = 148 + (i + 0.5) * gap
            x = 204 + 580 * scaled(v)
            items.append(label(48, y + 9, name, 26))
            items.append(
                f'<rect x="{min(zero, x)}" y="{y - height / 2}" width="{abs(x - zero)}" height="{height}" fill="#087c75"/>'
            )
            items.append(label(910, y + 9, format(v, "f"), 28, "end", 650))
    else:
        times = [stamp(t) for t in labels]
        points = [
            (142 + 726 * (t - times[0]) / (times[-1] - times[0]), 422 - 246 * scaled(v))
            for t, v in zip(times, values)
        ]
        path = " ".join(f"{x},{y}" for x, y in points)
        items.append(f'<polyline points="{path}" fill="none" stroke="#087c75" stroke-width="5"/>')
        for (x, y), name, v in zip(points, labels, values):
            items.append(f'<circle cx="{x}" cy="{y}" r="7" fill="#087c75"/>')
            items.append(label(x, y - 16, format(v, "f"), 23, "middle", 650))
            items.append(label(x, 462, name, 19, "middle"))
    return "".join(items)


def render_html(spec):
    if not isinstance(spec, dict):
        raise ValueError("请提供图表对象")
    lang, kind, nature = (text(spec, k) for k in ("lang", "type", "nature"))
    if (
        lang not in LABELS
        or kind not in ("bar", "line")
        or nature not in ("synthetic", "internal", "observed")
    ):
        raise ValueError("请核对图表语言、类型和数据性质")
    words = LABELS[lang]
    metric, unit, source = (text(spec, k) for k in ("metric", "unit", "source"))
    if metric.casefold() in ("category", "value", "time") or not any(
        v.isalpha() or v in "%‰$¥€" for v in unit
    ):
        raise ValueError("请提供实际指标名称与单位")
    labels, values, period = read_series(spec, kind)
    heading = f"{metric}（{unit}）" if lang == "zh" else f"{metric} ({unit})"
    source = words["source"] + (" · " + source)
    graphic = (
        label(48, 72, heading, 39, weight=650)
        + label(48, 113, period)
        + label(909, 70, words[nature], 24, "end", 600, "#087066")
        + plot(kind, labels, values)
        + label(48, 526, source, 21)
    )
    body = "".join(
        f'<tr><th scope="row">{escape(k)}</th><td>{v:f}</td></tr>' for k, v in zip(labels, values)
    )
    title = escape(heading)
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title}</title><style>
body{{margin:auto;max-width:960px;color:#203849;font:18px/1.5 "PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}}
svg{{display:block;width:100%;background:#f9fbf9}}table{{width:100%;border-collapse:collapse;overflow-wrap:anywhere}}
caption,th,td{{text-align:left;border-bottom:1px solid #ccd6d6;padding:12px}}
</style></head><body>
<svg id="chart" viewBox="0 0 960 560" role="img" aria-label="{title}">
<path d="M48 490h864" stroke="#ccd6d6"/>{graphic}</svg>
<table><caption>{title} · {period} · {words[nature]} · {escape(source)}</caption>
<thead><tr><th>{words[kind]}</th><th>{title}</th></tr></thead><tbody>{body}</tbody></table>
</body></html>"""


def check_layout(graphic):
    fits = graphic.evaluate("""svg => {
        const boxes = [...svg.querySelectorAll('text')].map(n=>n.getBBox())
        const bar = svg.querySelector("rect")
        if (bar && boxes.some(b=>b.y>120 && b.y<420 && b.x<784 && b.x+b.width>204)) return false
        return boxes.every((b,i)=>b.x>=0 && b.y>=0 && b.x+b.width<=960 && b.y+b.height<=560 &&
            boxes.slice(0,i).every(a=>a.x+a.width<=b.x || b.x+b.width<=a.x ||
                                    a.y+a.height<=b.y || b.y+b.height<=a.y))
    }""")
    if not fits:
        raise ValueError("图中文字重叠或超出边界，请缩短标签、换算单位或拆图")


def main():
    parser = argparse.ArgumentParser(description="在本机生成 960×560 分类对比图或折线图")
    parser.add_argument(
        "--data", required=True, type=Path, help="含指标、时段、单位、数据性质和原始值的 JSON"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="PNG 路径，同目录保留同名 HTML 数据表"
    )
    args = parser.parse_args()
    from output_paths import source_path, delivery_path
    from playwright.sync_api import Error as PlaywrightError

    try:
        spec = json.loads(source_path(args.data).read_bytes(), parse_float=Decimal)
        document = render_html(spec)
        png = delivery_path(args.output)
        html = png.with_suffix(".html")
        if png.suffix.lower() != ".png" or any(f.exists() or f.is_symlink() for f in (html, png)):
            raise ValueError("请使用新的 PNG 文件名，并为同名 HTML 留出位置")
        image = render_png(document, selector="#chart", widths=(960,), scale=1, check=check_layout)
        with atomic_output(html, overwrite=False) as tmp:
            tmp.write_text(document, encoding="utf-8")
        with atomic_output(png, overwrite=False) as tmp:
            tmp.write_bytes(image)
    except InvalidOperation:
        parser.error("数值超出可读范围，请换算单位后重试")
    except PlaywrightError:
        parser.error("本机 Chromium 渲染未完成，请检查浏览器环境；数据未上传")
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f"已输出本地图表 {png.name} 和 {html.name}")


if __name__ == "__main__":
    main()
