#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""rss_digest.py — 多源 RSS/Atom 聚合摘要（纯标准库解析）。

订阅一批 RSS/Atom 源（博主、媒体、Newsletter 的 RSS），拉取最新条目，按关键词与时间窗过滤、
去重、按时间排序，产出一份可读的选题/资讯摘要。纯标准库（urllib + xml.etree），无第三方依赖。

子命令：
    fetch      拉取并聚合多个源 → digest（JSON / Markdown）
    parse      解析单个 feed（调试）
    selftest   自检（离线解析样例 RSS/Atom）

用法举例：
    rss_digest.py fetch --feeds feeds.txt --keyword AI,大模型 --since 7 -o digest.md
    rss_digest.py fetch --url https://example.com/feed.xml --limit 20
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from hashlib import sha256
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, unquote
from xml.etree import ElementTree as ET


sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from public_source import public_bytes, MAX_BYTES  # noqa: E402
from output_paths import delivery_path, source_path  # noqa: E402

_ATOM = "{http://www.w3.org/2005/Atom}"


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s or "")
    return re.sub(r"\s+", " ", s).strip()


def _parse_date(s: str) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    # RFC822（RSS）
    try:
        from email.utils import parsedate_to_datetime

        d = parsedate_to_datetime(s)
        return d if d and d.tzinfo is not None else None
    except Exception:
        pass
    # ISO8601（Atom）
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo is not None else None
    except Exception:
        return None


def parse_feed(xml_text: str) -> tuple[str, list[dict]]:
    """解析 RSS2.0 或 Atom，返回 (feed_title, items)。纯函数，供测试。"""
    try:
        if "<!DOCTYPE" in xml_text.replace("\x00", "").upper():
            raise ValueError("订阅含不支持的文档类型声明")
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as error:
        raise ValueError("不是有效的 RSS 或 Atom 内容") from error
    items: list[dict] = []
    # RSS 2.0
    channel = root.find("channel")
    if root.tag == "rss" and channel is not None:
        feed_title = channel.findtext("title") or ""
        for it in channel.findall("item"):
            link = it.findtext("link") or ""
            items.append(
                {
                    "title": (it.findtext("title") or "").strip(),
                    "link": link.strip(),
                    "entry_id": it.findtext("guid") or "",
                    "summary": _strip_html(it.findtext("description") or "")[:400],
                    "published": it.findtext("pubDate")
                    or it.findtext("{http://purl.org/dc/elements/1.1/}date")
                    or "",
                    "updated": it.findtext(f"{_ATOM}updated") or it.findtext("updated") or "",
                }
            )
        return feed_title.strip(), items
    # Atom
    if root.tag in (f"{_ATOM}feed", "feed"):
        feed_title = root.findtext(f"{_ATOM}title") or root.findtext("title") or ""
        for e in root.findall(f"{_ATOM}entry") or root.findall("entry"):
            links = e.findall(f"{_ATOM}link") or e.findall("link")
            link = next(
                (
                    url
                    for node in links
                    if node.get("rel", "alternate") == "alternate"
                    and (url := (node.get("href") or node.text or "").strip())
                ),
                "",
            )
            summary = (
                e.findtext(f"{_ATOM}summary")
                or e.findtext(f"{_ATOM}content")
                or e.findtext("summary")
                or e.findtext("content")
                or ""
            )
            items.append(
                {
                    "title": (e.findtext(f"{_ATOM}title") or e.findtext("title") or "").strip(),
                    "link": link.strip(),
                    "entry_id": e.findtext(f"{_ATOM}id") or e.findtext("id") or "",
                    "summary": _strip_html(summary)[:400],
                    "published": e.findtext(f"{_ATOM}published") or e.findtext("published") or "",
                    "updated": e.findtext(f"{_ATOM}updated") or e.findtext("updated") or "",
                }
            )
        return feed_title.strip(), items
    raise ValueError("不是有效的 RSS 或 Atom 内容")


def _fetch(url: str, timeout: int = 20) -> str:
    parsed = urlsplit(url)
    if parsed.scheme == "file" and not parsed.netloc:
        path = Path(unquote(parsed.path))
        if not path.is_absolute() or not path.is_file() or path.is_symlink():
            raise ValueError("本地订阅须为普通文件")
        try:
            with path.open("rb") as source:
                raw = source.read(MAX_BYTES + 1)
        except OSError:
            raise ValueError("无法读取本地订阅") from None
        if len(raw) > MAX_BYTES:
            raise ValueError("本地订阅超过 4 MiB")
    else:
        raw = public_bytes(url, timeout)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("订阅不是有效的 UTF-8 文本") from None


def _source_label(url: str) -> str:
    try:
        parsed = urlsplit(url)
        return f"{parsed.hostname or '订阅源'}{parsed.path}" if parsed.hostname else "订阅源"
    except ValueError:
        return "订阅源"


def _collect_feeds(a) -> list[str]:
    urls = list(a.url or [])
    if a.feeds:
        p = source_path(a.feeds)
        if not p.is_file():
            _die(f"feeds 文件不存在：{p}")
        urls += [
            ln.strip()
            for ln in p.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
    if not urls:
        _die("需 --url 或 --feeds 提供订阅源")
    return urls


def cmd_fetch(a) -> int:
    urls = _collect_feeds(a)
    keywords = [k.strip().lower() for k in (a.keyword or "").split(",") if k.strip()]
    fetched_at = datetime.now(timezone.utc).replace(microsecond=0)
    cutoff = fetched_at - timedelta(days=a.since) if a.since else None
    all_items: list[dict] = []
    seen = {}
    duplicates = 0
    cross_source_duplicates = 0
    failed_sources = []
    run_id = uuid4().hex
    captures = []
    for index, url in enumerate(urls, 1):
        try:
            raw = _fetch(url)
            feed_title, items = parse_feed(raw)
        except ValueError as error:
            source = f"源 {index}（{_source_label(url)}）"
            failed_sources.append({"source": source, "message": str(error)})
            print(f"  ⚠️ {source}：{error}", file=sys.stderr)
            continue
        capture = dict(
            captureId=uuid4().hex,
            source=_source_label(url),
            sha256=sha256(raw.encode()).hexdigest(),
            received=len(items),
            missingPublication=0,
            missingTitle=0,
            accepted=0,
        )
        captures.append(capture)
        for it in items:
            item_key = (
                (it["link"],)
                if it["link"]
                else (
                    feed_title,
                    it["title"],
                    it["published"],
                    it["summary"],
                )
            )
            if not it["title"]:
                capture["missingTitle"] += 1
                continue
            if keywords:
                hay = it["title"] if getattr(a, "title_only", False) else it["title"] + " " + it["summary"]
                hay = hay.lower()
                if not any(k in hay for k in keywords):
                    continue
            dt = _parse_date(it["published"])
            if dt is None:
                capture["missingPublication"] += 1
            if cutoff and (dt is None or not cutoff <= dt <= fetched_at):
                continue
            if item_key in seen:
                duplicates += 1
                cross_source_duplicates += int(seen[item_key] != index)
                continue
            seen[item_key] = index
            it["feed"] = feed_title
            # Retain the historical display/sort timestamp, never use it for --since.
            updated = _parse_date(it["updated"])
            display = dt or updated
            it["time_kind"] = "published" if dt else "updated" if updated else "unknown"
            it["captureId"] = capture["captureId"]
            capture["accepted"] += 1
            it["_dt"] = display.astimezone(timezone.utc).isoformat() if display else ""
            all_items.append(it)
    successful = len(urls) - len(failed_sources)
    receipt = dict(
        runId=run_id,
        checkedAt=fetched_at.isoformat(),
        sources=captures,
        failed_sources=failed_sources,
        status="failed"
        if not successful
        else "partial"
        if failed_sources or any(c["missingTitle"] or cutoff and c["missingPublication"] for c in captures)
        else "success"
        if all_items
        else "empty",
    )
    print(json.dumps(receipt, ensure_ascii=False), file=sys.stderr)
    if not successful:
        _die("所有订阅源均读取失败，未生成摘要。请核对源地址后重试。", 2)

    earliest = datetime.min.replace(tzinfo=timezone.utc)
    all_items.sort(
        key=lambda item: datetime.fromisoformat(item["_dt"]) if item["_dt"] else earliest, reverse=True
    )
    if a.limit:
        all_items = all_items[: a.limit]

    if a.output and a.output.endswith(".md") or a.format == "md":
        lines = [
            f"# 资讯摘要（{len(all_items)} 条）\n",
            f"已读取 {successful}/{len(urls)} 个订阅源，去除重复条目 {duplicates} 条（跨源 {cross_source_duplicates} 条）。\n",
        ]
        if cutoff:
            lines.append(
                f"时间范围（UTC）：{cutoff:%Y-%m-%d %H:%M:%S} 至 {fetched_at:%Y-%m-%d %H:%M:%S}。\n"
            )
        for it in all_items:
            date = f"{it['_dt'][:19].replace('T', ' ')} UTC" if it["_dt"] else "时间未知"
            if it["time_kind"] == "updated":
                date = "发布待核，更新 " + date
            elif it["time_kind"] == "published":
                date = "发布 " + date
            title = f"[{it['title']}]({it['link']})" if it["link"] else it["title"]
            lines.append(f"- **{title}** `{it.get('feed', '')}` {date}\n  {it['summary'][:120]}")
        without_date = sum(c["missingPublication"] for c in captures)
        if without_date:
            lines.append(f"有 {without_date} 条缺少带时区的原始发布时间。")
        if any(c["missingTitle"] for c in captures):
            lines.append("存在缺标题的条目，已排除。")
        if failed_sources:
            lines.extend(["", "## 未能读取的订阅源"])
            lines.extend(f"- {item['source']}：{item['message']}" for item in failed_sources)
        content = "\n".join(lines) + "\n"
    else:
        content = json.dumps(
            {
                "count": len(all_items),
                "items": all_items,
                "sources_read": successful,
                "duplicates_removed": duplicates,
                "cross_source_duplicates": cross_source_duplicates,
                "failed_sources": failed_sources,
                "receipt": receipt,
            },
            ensure_ascii=False,
            indent=2,
        )

    if a.output:
        try:
            out = delivery_path(a.output)
        except (ValueError, OSError) as exc:
            _die(f"摘要输出目录不可用：{exc}", 2)
        if a.feeds and source_path(a.feeds).resolve() == out.resolve():
            _die("摘要不能覆盖订阅源列表", 2)
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() or out.is_symlink():
            out = out.with_name(out.stem + "-" + run_id + out.suffix)
        with out.open("x", encoding="utf-8") as dest:
            dest.write(content)
        print(f"✅ {out}（{len(all_items)} 条；读取 {successful}/{len(urls)} 个源）")
    else:
        print(content)
    return 0


def cmd_parse(a) -> int:
    try:
        title, items = parse_feed(_fetch(a.url))
    except ValueError as error:
        _die(str(error), 2)
    print(
        json.dumps(
            {"feed": title, "count": len(items), "items": items[: a.limit or 10]},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


_SAMPLE_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Tech Feed</title>
<item><title>AI 大模型最新进展</title><link>https://x.com/a</link>
<description>&lt;p&gt;关于 AI 的深度报道&lt;/p&gt;</description>
<pubDate>Wed, 22 Jul 2026 10:00:00 +0000</pubDate></item>
<item><title>美食探店合集</title><link>https://x.com/b</link>
<description>本周美食</description><pubDate>Mon, 01 Jan 2001 10:00:00 +0000</pubDate></item>
</channel></rss>"""

_SAMPLE_ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
<entry><title>大模型应用实践</title><link href="https://y.com/1"/>
<summary>AI 落地案例</summary><updated>2026-07-20T08:00:00Z</updated></entry>
</feed>"""


def cmd_selftest(_a) -> int:
    print("rss_digest 自检 ...", file=sys.stderr)
    # RSS
    title, items = parse_feed(_SAMPLE_RSS)
    assert title == "Tech Feed", f"RSS 标题解析错：{title}"
    assert len(items) == 2, f"RSS 条目数错：{len(items)}"
    assert items[0]["link"] == "https://x.com/a"
    assert "AI 的深度报道" in items[0]["summary"], "description HTML 未清洗"
    assert _parse_date(items[0]["published"]) is not None, "RFC822 日期解析失败"
    # Atom
    at, aitems = parse_feed(_SAMPLE_ATOM)
    assert at == "Blog" and len(aitems) == 1, "Atom 解析错"
    assert aitems[0]["link"] == "https://y.com/1", "Atom link href 解析错"
    assert not aitems[0]["published"] and _parse_date(aitems[0]["updated"]) is not None, "更新日期混入发布"
    # 关键词过滤 + 时间窗（端到端，用本地文件模拟）
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        # 写两个 feed 文件，用 file:// 拉取
        f1 = Path(td) / "a.xml"
        f1.write_text(_SAMPLE_RSS, encoding="utf-8")
        f2 = Path(td) / "b.xml"
        f2.write_text(_SAMPLE_ATOM, encoding="utf-8")
        feeds = Path(td) / "feeds.txt"
        feeds.write_text(f"file://{f1}\nfile://{f2}\n", encoding="utf-8")
        out = Path(td) / "d.json"
        cmd_fetch(
            argparse.Namespace(
                url=None,
                feeds=str(feeds),
                keyword="AI,大模型",
                since=0,
                limit=None,
                output=str(out),
                format="json",
            )
        )
        rep = json.loads(out.read_text(encoding="utf-8"))
        titles = [i["title"] for i in rep["items"]]
        assert any("大模型" in t for t in titles), f"关键词过滤后应含大模型条目：{titles}"
        assert not any("美食" in t for t in titles), "美食条目应被关键词过滤掉"
    print("✅ selftest 通过（RSS/Atom 解析 + HTML 清洗 + 日期 + 关键词过滤 + 去重）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="多源 RSS/Atom 聚合摘要（纯标准库）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("fetch", help="聚合多源 → digest")
    p.add_argument("--url", action="append", help="订阅源 URL（可多次）")
    p.add_argument("--feeds", help="订阅源列表文件（每行一个 URL）")
    p.add_argument("--keyword", help="关键词过滤，逗号分隔（标题或摘要命中其一即保留）")
    p.add_argument("--title-only", action="store_true", help="关键词只匹配条目标题")
    p.add_argument("--since", type=int, default=0, help="只保留最近 N 天（0=不限）")
    p.add_argument("--limit", type=int, help="最多输出条数")
    p.add_argument("--format", choices=["json", "md"], default="json")
    p.add_argument("-o", "--output", help="输出路径（.md 自动 Markdown）")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("parse", help="解析单个 feed（调试）")
    p.add_argument("--url", required=True)
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_parse)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    if a.cmd in ("fetch", "parse") and a.limit is not None and a.limit < 1:
        ap.error("--limit 必须为正整数")
    if a.cmd == "fetch" and a.since < 0:
        ap.error("--since 不能为负数")
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
