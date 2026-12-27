"""Rank selected public subscriptions, or export a local snapshot of explicitly chosen feeds."""

from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "ref_src",
}


def canonical(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = re.sub(r"/+$", "", parts.path) or "/"
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in TRACKING])
    return urlunsplit(("", host, path, query, ""))


def normalized_title(title: str) -> str:
    return re.sub(r"[^\w]+", " ", title.casefold(), flags=re.UNICODE).strip()


def duplicate(left: dict, right: dict) -> bool:
    if canonical(left["url"]) == canonical(right["url"]):
        return True
    a, b = normalized_title(left["title"]), normalized_title(right["title"])
    return len(a) >= 18 and len(b) >= 18 and SequenceMatcher(None, a, b).ratio() >= 0.94


def rank_items(groups: list[dict]) -> list[dict]:
    """Deduplicate sources and use public chart positions, without a custom editorial score."""
    merged: list[dict] = []
    for group in groups:
        for item in group["items"]:
            existing = next((row for row in merged if duplicate(row, item)), None)
            hit = {"source": group["id"], "rank": item["rank"]}
            if existing is None:
                merged.append(dict(item, source_hits=[hit]))
            else:
                existing["source_hits"].append(hit)
                if len(item.get("summary", "")) > len(existing.get("summary", "")):
                    existing["summary"] = item["summary"]
                if not existing.get("image") and item.get("image"):
                    existing["image"] = item["image"]
    for item in merged:
        hits = item["source_hits"]
        item["source_count"] = len({hit["source"] for hit in hits})
        item["best_rank"] = min(hit["rank"] for hit in hits)
    merged.sort(
        key=lambda row: (
            -row["source_count"],
            row["best_rank"],
            row["title"].casefold(),
        )
    )
    return [dict(row, rank=rank) for rank, row in enumerate(merged, 1)]


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    from ..editorial_flow_charts_daily import _collect
    from ..editorial_flow_feeds import _PRESETS, _public_bytes
    from ..scheduled_effects import offline_enabled

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--source",
        choices=sorted(_PRESETS),
        action="append",
        required=True,
        help="选择公开订阅，可多次指定。"
        + "、".join(f"{k} {v[0]}" for k, v in _PRESETS.items()),
    )
    args = parser.parse_args()
    if offline_enabled():
        parser.error("离线演练期间请使用本机快照")
    if len(args.source) != len(set(args.source)):
        parser.error("请移除重复的公开订阅")
    result = _collect(lambda: None, _public_bytes, args.source)
    write_atomic(args.output, result)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "coverage": result["coverage"],
                "selected": len(result["items"]),
            },
            ensure_ascii=False,
        )
    )
    return 0 if result["coverage"]["fresh"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
