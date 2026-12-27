#!/usr/bin/env python3
"""Check title form and unconfirmed sequence markers in a proposed matrix."""
import argparse
import json
import re
import sys
from pathlib import Path


QUESTION = re.compile(r"(?:如何|怎样|怎么|为什么|为何|哪些|什么|哪种|哪类|哪一|何时|哪里|谁|多少|\b(?:how|what|why|which|where|when|who)\b)", re.I)
SEQUENCE = re.compile(r"(?:首次|初次|第一次|首篇|开篇|第[一二三四五六七八九十百\d]+(?:次|篇|期|集|回|天)|[（(][一二三四五六七八九十\d]+[）)])")


def check(payload, open_questions=False):
    if not isinstance(payload, dict) or not isinstance(payload.get("cells"), list) or not payload["cells"]:
        raise ValueError("cells 必须是非空数组")
    results = []
    for index, cell in enumerate(payload["cells"], 1):
        if not isinstance(cell, dict) or not isinstance(cell.get("title"), str) or not cell["title"].strip():
            raise ValueError(f"第 {index} 格缺少标题")
        confirmed = cell.get("sequence_confirmed", False)
        if not isinstance(confirmed, bool):
            raise ValueError(f"第 {index} 格 sequence_confirmed 必须为布尔值")
        title = cell["title"].strip()
        issues = []
        if open_questions and (not title.endswith(("?", "？")) or not QUESTION.search(title)):
            issues.append("标题需为具体开放问句，须人工复核语义")
        if not confirmed and SEQUENCE.search(title):
            issues.append("标题含未经确认的首次或序号")
        results.append({"cell": index, "issues": issues})
    return {"ok": all(not row["issues"] for row in results), "cells": results,
            "note": "形式检查不证明问句开放性、事实或素材内容；须逐格人工复核。"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--open-questions", action="store_true")
    args = parser.parse_args()
    try:
        result = check(json.loads(Path(args.input).read_text(encoding="utf-8")), args.open_questions)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
