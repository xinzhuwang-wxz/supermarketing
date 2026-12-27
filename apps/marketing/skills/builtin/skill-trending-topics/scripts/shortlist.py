#!/usr/bin/env python3
"""Build a hot-topic shortlist from captured feeds and reviewed originals."""

import argparse
from datetime import date
from html import escape
import json
from pathlib import Path
from urllib.parse import urlsplit


def field(obj, name):
    value = obj[name]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 缺少有效文字")
    return escape(" ".join(value.split()), quote=False).replace("|", "&#124;")


def url_key(value):
    parsed = urlsplit(value)
    return parsed.scheme, parsed.netloc.casefold(), parsed.path.rstrip("/"), parsed.query


def category(item, start, end, feed_links):
    if item.get("related") is not True:
        return "相关性未确认" if item.get("related") is None else "与本主题无直接关联"
    link = item.get("original")
    if item.get("originalRead") is not True or not isinstance(link, str):
        return "原文待核实"
    parsed = urlsplit(link)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.hostname in ("s.weibo.com", "60s.viki.moe", "v2.xxapi.cn")
            or url_key(link) in feed_links
            or any(segment in ("search", "hot", "hotlist") for segment in parsed.path.casefold().split("/"))
            or not parsed.path.strip("/")):
        return "仅有入口，原文待核实"
    published = item.get("originalPublishedAt")
    if published is None:
        return "原文发布时间待核实"
    day = date.fromisoformat(published)
    if not start <= day <= end:
        return "原文发布时间不在指定范围"
    return None


def render(data):
    start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
    limit = data["limit"]
    if end < start or type(limit) is not int or limit < 1:
        raise ValueError("观察窗或推荐条数无效")
    lines = [
        f"# 热点选题复核 · {field(data, 'topic')}",
        "",
        f"原文时间范围 {start} 至 {end}（含首尾）。记录查询时间 {field(data, 'checkedAt')}。",
        f"输入范围 · {field(data, 'evidenceLabel')}。",
        "",
        "## 来源回执",
        "",
    ]
    for source in data["feeds"]:
        lines.append(f"- {field(source, 'name')} · {field(source, 'result')} · {field(source, 'url')}")
    selected, waiting, reviewed = [], [], set()
    feed_links = {url_key(source["url"]) for source in data["feeds"] if source.get("kind") == "feed"}
    for item in data["candidates"]:
        title = field(item, "title")
        reason = category(item, start, end, feed_links)
        if not reason:
            key = url_key(item["original"])
            if key in reviewed:
                reason = "重复的已核原文"
            else:
                reviewed.add(key)
        if reason:
            note = f" 线索 · {field(item, 'lead')}。" if item.get("lead") else ""
            waiting.append(f"- {title} · {reason}。{note}")
        elif len(selected) < limit:
            selected.append(f"- {title} · 原文发布 {field(item, 'originalPublishedAt')} · "
                            f"{field(item, 'original')}\n  - 编辑角度 · {field(item, 'angle')}。")
        else:
            waiting.append(f"- {title} · 有已核原文，超出本次条数上限。")
    lines.extend(["", f"## 已核推荐（{len(selected)} 条）", "",
                  *(selected or ["本次未取得同时满足相关、已读原文和指定时间的候选。"]),
                  "", "## 待核或不推荐", "", *(waiting or ["本次无其他候选。"]), "",
                  "榜单和搜索入口用于发现线索。查询时间不代替榜单更新时间或原文发布日期。", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(render(json.loads(args.input.read_text(encoding="utf-8"))), end="")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        parser.exit(1, f"热点简报未生成：{error}\n")


if __name__ == "__main__":
    main()
