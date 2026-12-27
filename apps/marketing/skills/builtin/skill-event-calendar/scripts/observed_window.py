#!/usr/bin/env python3
"""List date-verified nodes and undated leads for a fixed planning window."""

import argparse
from datetime import date
from html import escape
import json
from pathlib import Path
from urllib.parse import urlsplit

from lunar import festival_dates


def cell(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("节点名称、来源、范围或待核理由不能为空")
    return escape(" ".join(value.split()), quote=False).replace("|", "&#124;")


def lunar_dates(row):
    return festival_dates(row["festival"], row["solar_year"], xiaonian_day=row.get("lunar_day", 23))


def bounds(row):
    kind = row["kind"]
    if kind == "lunar":
        day = next(iter(lunar_dates(row)), None)
        if day is None:
            raise ValueError("所选公历年没有这个节日")
        return day, day, "农历换算"
    if kind == "gregorian":
        day = date.fromisoformat(row["date"])
        return day, day, "固定公历"
    if kind == "official":
        source = urlsplit(row["source"])
        if source.scheme != "https" or not source.hostname:
            raise ValueError("官方公告需要有效 HTTPS 来源")
        start, end = date.fromisoformat(row["date"]), date.fromisoformat(row["end_date"])
        if end < start:
            raise ValueError("官方日期区间的结束早于开始")
        return start, end, "官方公告"
    raise ValueError(f"未知节点口径：{kind}")


def render(data):
    start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
    if end < start:
        raise ValueError("观察范围的结束早于开始")
    if not isinstance(data["events"], list):
        raise ValueError("events 应为节点列表")
    observed, unverified = [], []
    for row in data["events"]:
        label = cell(row["title"])
        if row["kind"] == "unverified":
            unverified.append(f"- {label} · {cell(row['reason'])}")
            continue
        if row["kind"] == "lunar":
            if row["festival"] == "小年" and "lunar_day" not in row:
                unverified.append(f"- {label} · 请核对当地小年在腊月二十三还是二十四")
                continue
            periods = [(day, day, "农历换算") for day in lunar_dates(row)]
        else:
            periods = [bounds(row)]
        for first, last, method in periods:
            if first <= end and last >= start:
                period = str(first) if first == last else f"{first} 至 {last}"
                observed.append((first, f"| {period} | {label} | {method} | {cell(row['source'])} |"))
    return "\n".join([
        "# 内容节点日历",
        "",
        f"观察范围 {start} 至 {end}（含首尾）。范围 {cell(data['region'])}。",
        "",
        f"## 已有日期依据（{len(observed)} 条）",
        "",
        "| 日期 | 节点 | 日期口径 | 依据 |",
        "| --- | --- | --- | --- |",
        *[line for _, line in sorted(observed)],
        "",
        "## 待确认时间",
        "",
        *(unverified or ["本次输入没有待确认的节点。"]),
        "",
        "仅列本次输入覆盖的依据。商家营业、排期和发布另行确认。",
        "",
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(render(json.loads(args.input.read_text(encoding="utf-8"))), end="")
    except (TypeError, ValueError, KeyError, AttributeError, OSError) as exc:
        parser.exit(1, f"节点日历未生成：{exc}\n")


if __name__ == "__main__":
    main()
