#!/usr/bin/env python3
"""Validate an editor's draft scores and save an internal Markdown review."""

import argparse
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import mkdtemp

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import OUTPUTS_DIR, validate_output_path  # noqa: E402

STANDARD_DIMENSIONS = ("钩子强度", "声音匹配度", "价值密度", "结构与格式", "发布就绪度")
BASES = {
    "text_only": "仅依据草稿文本，未使用历史表现数据。",
    "generic": "参考通用模式进行文本审阅，未使用历史表现数据。",
    "history": "评分方声明参考了历史样本。样本和模式匹配由评分方核查。",
}


def number(value):
    if type(value) is int:
        return Decimal(value)
    if isinstance(value, Decimal) and value.is_finite():
        return value
    raise ValueError("分值和合计必须为有限数字")


def literal(text):
    longest_run = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest_run + 1)
    return f"{fence}text\n{text}\n{fence}"


def markdown_label(text):
    return re.sub(r"([\\`*_{}\[\]()#+.!<>|&~@=\-$^:])", r"\\\1", text)


def save_review(data):
    if not isinstance(data, dict):
        raise ValueError("评分输入必须为 JSON 对象")
    source, rows = data.get("source"), data.get("rows")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("请提供非空草稿原文")
    if not isinstance(rows, list) or not rows:
        raise ValueError("请提供至少一个评分维度")
    basis = data.get("basis")
    if not isinstance(basis, str) or basis not in BASES:
        raise ValueError("请明确评价来源：text_only、generic 或 history")
    rubric = data.get("rubric")
    if rubric not in ("standard", "custom"):
        raise ValueError("请选择 standard 或 custom 评分标准")
    if rubric == "custom" and basis == "generic":
        raise ValueError("自定义内审缺历史时应仅依据草稿文本")
    reviewer = data.get("reviewer")
    if reviewer not in ("编辑", "模型"):
        raise ValueError("请明确评分方：编辑或模型")

    dimensions = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("每个维度必须为 JSON 对象")
        name, evidence = row.get("name"), row.get("evidence")
        if not isinstance(name, str) or not name.strip() or len(name.splitlines()) != 1:
            raise ValueError("维度名必须是单行非空文本")
        name = name.strip()
        if name in dimensions:
            raise ValueError(f"评分维度重复：{name}")
        if not isinstance(evidence, str) or not evidence.strip() or evidence not in source:
            raise ValueError(f"{name} 的证据必须逐字出现在草稿原文中")
        score, maximum = number(row.get("score")), number(row.get("max"))
        minimum = number(row.get("min", 1 if rubric == "standard" else 0))
        if not 0 <= minimum < maximum or not minimum <= score <= maximum:
            raise ValueError(f"{name} 的分值超出有效范围")
        if rubric == "standard" and (minimum != 1 or maximum != 10 or score != score.to_integral_value()):
            raise ValueError("标准五维每项必须在 1–10 分内取整数")
        dimensions[name] = (score, maximum, minimum, evidence)

    if rubric == "standard" and set(dimensions) != set(STANDARD_DIMENSIONS):
        raise ValueError("标准评分必须包含全部五个既定维度")
    total = number(data.get("total"))
    maximum_total = number(data.get("max_total"))
    score_sum = sum(Fraction(row[0]) for row in dimensions.values())
    max_sum = sum(Fraction(row[1]) for row in dimensions.values())
    if (total, maximum_total) != (score_sum, max_sum):
        raise ValueError("提交的实得总分或总满分与逐项合计不一致")

    lines = [
        "# 帖子草稿评分卡",
        f"评分方（提交时标注）**{reviewer}**。{BASES[basis]}",
        "分数是审稿判断。脚本核验原文引用、分值范围和合计。"
        "无法由这份评分推断实际曝光、互动、转化、审核通过概率或合规结论。",
        f"**合计 {total:f}/{maximum_total:f}**",
        "## 草稿原文",
        literal(source),
        "## 逐项评分及原文证据",
    ]
    ordered_names = STANDARD_DIMENSIONS if rubric == "standard" else dimensions
    for name in ordered_names:
        score, maximum, minimum, evidence = dimensions[name]
        lines.append(f"### {markdown_label(name)} · {score:f}/{maximum:f}（范围 {minimum:f}–{maximum:f}）")
        lines.append(literal(evidence))

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="帖子草稿评分-", dir=OUTPUTS_DIR))
    target = validate_output_path(folder / "评分报告.md")
    target.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return {"file": target.relative_to(OUTPUTS_DIR.resolve()).as_posix()}


def main():
    parser = argparse.ArgumentParser(description="从标准输入读取草稿评分 JSON 并生成审阅 Markdown")
    parser.parse_args()
    try:
        result = save_review(json.load(sys.stdin, parse_float=Decimal))
    except (ValueError, OSError) as error:
        parser.exit(1, f"错误：{error}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
