#!/usr/bin/env python3
"""Verify exact quotations and save scoped edits without rewriting other text."""

import argparse
import json
from pathlib import Path

from artifact_checkpoints import atomic_output
from wordcount import count
from output_paths import delivery_path, source_path


def text(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 必须是非空文本")
    return value


def validate_literals(data, source, revised):
    protected = data.get("preserve", [])
    if not isinstance(protected, list) or any(
        not isinstance(line, str) or not line.strip() for line in protected
    ):
        raise ValueError("preserve 应为原文中必须逐字保留的片段列表")
    for literal in protected:
        if literal not in source:
            raise ValueError(f"原文不含要求逐字保留的文字：{literal}")
        if literal not in revised:
            raise ValueError(f"成稿缺少原文要求逐字保留的文字：{literal}")


def condense(data):
    source, summary = text(data, "source"), text(data, "summary")
    maximum = data.get("maximum")
    metric = data.get("metric", "social_count")
    if type(maximum) is not int or maximum < 1 or metric not in ("social_count", "cjk_chars"):
        raise ValueError("需要正整数字数上限和受支持的计数口径")
    used = count(summary)[metric]
    original = count(source)[metric]
    if used > maximum:
        raise ValueError(f"摘要 {used} 字，超过 {maximum} 字上限")
    if used >= original:
        raise ValueError("摘要需要比原文明显缩短")
    validate_literals(data, source, summary)
    extracts = data.get("extracts", [])
    if not isinstance(extracts, list) or any(
        not isinstance(quote, str) or not quote.strip() or quote not in source for quote in extracts
    ):
        raise ValueError("摘句须是原文中逐字连续的片段")
    metric_label = "汉字数" if metric == "cjk_chars" else "社媒字数"
    sections = ["# 摘要", "", summary]
    if extracts:
        sections.extend(["", "## 原文摘句", "", "\n\n".join(extracts)])
    sections.extend(["", f"{metric_label} · 原文 {original}，摘要 {used}，上限 {maximum}。", ""])
    return "\n".join(sections)


def replace(data):
    source = text(data, "source")
    old, revised = text(data, "selected"), text(data, "revised")
    offset = source.find(old)
    if offset == -1 or source.find(old, offset + 1) != -1:
        raise ValueError("指定原文须在全文中只出现一次")
    if old == revised:
        raise ValueError("指定片段没有实际修改")
    validate_literals(data, old, revised)
    return source[:offset] + revised + source[offset + len(old):]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("condense", "replace"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        args.input = source_path(args.input)
        args.output = delivery_path(args.output)
        if args.input.resolve() == args.output.resolve():
            raise ValueError("请选择与输入不同的交付路径")
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("输入须为 JSON 对象")
        content = (condense if args.mode == "condense" else replace)(data)
        with atomic_output(args.output) as temporary:
            temporary.write_bytes(content.encode("utf-8"))
    except (OSError, ValueError) as error:
        parser.exit(1, f"文案未生成：{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
