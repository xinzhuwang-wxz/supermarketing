#!/usr/bin/env python3
"""Export a source and its proposed revisions to a single review document."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from artifact_checkpoints import atomic_output
from output_paths import delivery_path, source_path


def required(record, key):
    value = record.get(key) if isinstance(record, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 须填写文字")
    return value


def phrases(record, key):
    values = record.get(key, [])
    if not isinstance(values, list) or any(
        not isinstance(v, str) or not v.strip() for v in values
    ):
        raise ValueError(f"{key} 须为非空文字组成的列表")
    return values


def comparable(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


def facts(value):
    return Counter(
        re.findall(
            r'https?://[^\s<>\]\)。，、；！？“”"]+|[+−-]?\d+(?:[.,]\d+)*[%％]?|“[^”]+”|「[^」]+」|"[^"\n]+"',
            value,
        )
    )


def first_edit(source, body):
    start = next(
        (i for i, (a, b) in enumerate(zip(source, body)) if a != b),
        min(len(source), len(body)),
    )
    left, right = source[start : start + 24], body[start : start + 24]
    return f"首处差异在第 {start + 1} 个字符。原文「{left or '文末'}」，本版「{right or '文末'}」。"


def review(data):
    source = required(data, "source")
    style = required(data, "style")
    count = data.get("expectedCount")
    items = data.get("variants")
    if (
        type(count) is not int
        or count < 1
        or not isinstance(items, list)
        or len(items) != count
    ):
        raise ValueError("expectedCount 须为正整数且与 variants 数量一致")
    keep = phrases(data, "preserve")
    avoid = phrases(data, "unsupportedPhrases")
    if any(fragment not in source for fragment in keep):
        raise ValueError("preserve 含原文中没有的片段")
    seen = {comparable(source)}
    baseline = facts(source)
    lines = ["# 风格改写审阅稿", "", f"目标风格为{style}", "", "## 原文", "", source]
    for index, item in enumerate(items, 1):
        body = required(item, "body")
        note = item.get("editNote", "")
        if not isinstance(note, str):
            raise ValueError("editNote 须为文字")
        key = comparable(body)
        if key in seen:
            raise ValueError(f"版本 {index} 与原文或其他版本重复")
        seen.add(key)
        if any(fragment not in body for fragment in keep):
            raise ValueError(f"版本 {index} 缺少须逐字保留的原句")
        if any(comparable(fragment) in key for fragment in avoid):
            raise ValueError(f"版本 {index} 含缺乏依据的表达")
        if facts(body) != baseline:
            raise ValueError(f"版本 {index} 数字、引语或链接与原文不一致")
        lines.extend(
            [
                "",
                f"## 版本 {index}",
                "",
                body,
                "",
                f"原文 {len(source)} 字符，本版 {len(body)} 字符。",
                "",
                note.strip() or first_edit(source, body),
                "",
                "待确认：专名、否定词、限定条件、承诺强度与目标风格。",
            ]
        )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--receipt", action="store_true")
    args = parser.parse_args()
    try:
        data = json.loads(source_path(args.input).read_text(encoding="utf-8-sig"))
        document = review(data)
        target = delivery_path(args.output)
        with atomic_output(target, overwrite=False) as staged:
            staged.write_bytes(document.encode("utf-8"))
    except (OSError, ValueError, RuntimeError) as exc:
        if args.receipt:
            print(
                json.dumps(
                    dict(ok=False, status="error", error=str(exc)), ensure_ascii=False
                )
            )
        else:
            print(exc, file=sys.stderr)
        return 1
    result = dict(
        ok=True, status="ok", output=str(target.resolve()), count=len(data["variants"])
    )
    print(json.dumps(result, ensure_ascii=False) if args.receipt else target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
