"""Compare two search samples for one query and identify signs of early spread."""
from __future__ import annotations

from .protocol import MAX_ITEMS, CollectorError, timestamp

# Starting heuristics for review, to be tuned against repeated real observations.
MIN_INTERVAL_HOURS = 0.5
MAX_INTERVAL_HOURS = 24
FRESH_WORK_HOURS = 48
MIN_MATCHED_WORKS = 2
MIN_AUTHORS = 2
# Minimum absolute increase and hourly increase. Compare each metric to itself.
GROWTH_THRESHOLDS = {"likes": (10, 20), "comments": (3, 3), "shares": (3, 3)}


def _time(value: object) -> float | None:
    try:
        return timestamp(value)
    except CollectorError:
        return None


def _items(snapshot: dict) -> dict | None:
    items = snapshot.get("items")
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        return None
    by_id = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        work_id = item.get("id")
        if isinstance(work_id, str) and work_id.strip():
            by_id.setdefault(work_id, item)
    return by_id


def _deltas(before: dict, after: dict) -> dict:
    deltas = {}
    for metric in GROWTH_THRESHOLDS:
        start, end = before.get(metric), after.get(metric)
        if type(start) is int and type(end) is int and 0 <= start <= end:
            deltas[metric] = end - start
    return deltas


def assess_seed(previous: dict | None, current: dict) -> dict:
    """Assess the same query across two samples. A missing counter stays unknown.

    New works must have been published between scans. Growth must appear on
    overlapping works published in the preceding 48 hours. Author breadth
    counts known accounts, whose ownership or sponsorship can be shared.
    """
    result = {
        "status": "insufficient", "paid_status": "unknown", "reason": "invalid_snapshot",
        "interval_hours": None, "new_works": 0, "new_authors": 0, "matched_works": 0,
        "growing_works": 0, "growing_authors": 0,
    }
    if not isinstance(current, dict):
        return result
    end = _time(current.get("observed_at"))
    current_items = _items(current)
    if end is None or current_items is None:
        return result
    if previous is None:
        return {**result, "reason": "baseline_required"}
    if not isinstance(previous, dict):
        return result
    start = _time(previous.get("observed_at"))
    previous_items = _items(previous)
    if start is None or previous_items is None:
        return result
    hours = (end - start) / 3600
    result["interval_hours"] = round(hours, 3)
    if not MIN_INTERVAL_HOURS <= hours <= MAX_INTERVAL_HOURS:
        return {**result, "reason": "interval_outside_window"}

    new_authors, growing_authors = set(), set()
    for work_id, item in current_items.items():
        published = _time(item.get("published_at"))
        if published is None or not 0 <= end - published <= FRESH_WORK_HOURS * 3600:
            continue
        author = item.get("author_id")
        known_author = isinstance(author, str) and bool(author.strip())
        if work_id not in previous_items:
            if start < published:
                result["new_works"] += 1
                if known_author:
                    new_authors.add(author)
            continue

        before = previous_items[work_id]
        if published > start or not known_author or before.get("author_id") != author:
            continue
        deltas = _deltas(before, item)
        if not deltas:
            continue
        result["matched_works"] += 1
        if any(deltas[metric] >= max(minimum, hourly * hours)
               for metric, (minimum, hourly) in GROWTH_THRESHOLDS.items() if metric in deltas):
            result["growing_works"] += 1
            growing_authors.add(author)

    result.update(new_authors=len(new_authors), growing_authors=len(growing_authors))
    if result["matched_works"] < MIN_MATCHED_WORKS:
        return {**result, "reason": "insufficient_overlap"}
    if min(len(new_authors), len(growing_authors)) >= MIN_AUTHORS:
        return {**result, "status": "early_signal", "reason": "new_works_and_growth"}
    return {**result, "status": "watch", "reason": "awaiting_breadth_and_growth"}


def main() -> None:
    """Compare two bounded local snapshots from the same sampling method."""
    import argparse
    import json
    from pathlib import Path

    from .protocol import MAX_BYTES, safe_json

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("current", type=Path)
    args = parser.parse_args()
    try:
        snapshots = []
        for path in (args.previous, args.current):
            with path.open("rb") as stream:
                snapshots.append(safe_json(stream.read(MAX_BYTES + 1)))
    except (OSError, CollectorError):
        parser.error("无法读取快照，请检查 JSON 格式及 2 MiB 文件限制。")
    previous, current = snapshots
    if any(not isinstance(row, dict) for row in snapshots):
        parser.error("两份快照都需要是 JSON 对象。")
    sampling_key = previous.get("sampling_key")
    if not isinstance(sampling_key, str) or not sampling_key.strip() or sampling_key != current.get("sampling_key"):
        parser.error("两次观察的 sampling_key 必须一致且非空。")
    print(json.dumps({"sampling_key": sampling_key, **assess_seed(previous, current)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
