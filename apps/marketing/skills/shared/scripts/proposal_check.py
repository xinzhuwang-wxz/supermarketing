"""Render checked capacity and cost tables from a separate brief and proposed items."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from output_paths import source_path


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段 {key}")
        result[key] = value
    return result


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
        raise ValueError("请提供非空单行文本")
    return value.strip().replace("|", "&#124;")


def cents(value):
    if type(value) is not int or not 0 <= value <= 10**15:
        raise ValueError("金额必须用非负整数分表示")
    return value


def budget_table(brief, plan):
    budget = cents(brief["budgetCents"])
    fixed = brief.get("fixedCosts", {})
    if (
        not isinstance(fixed, dict)
        or not isinstance(plan["costs"], list)
        or not plan["costs"]
    ):
        raise ValueError("请提供分项费用和约定报价")
    expenses = {}
    for row in plan["costs"]:
        name = text(row["item"])
        if name in expenses:
            raise ValueError(f"重复费用项 {name}")
        expenses[name] = cents(row["cents"])
    for name, price in fixed.items():
        if expenses.get(text(name)) != cents(price):
            raise ValueError(f"约定报价缺失或金额改变：{name}")
    total = sum(expenses.values())
    exact = brief["budgetMode"]
    if exact not in ("exact", "ceiling"):
        raise ValueError("请明确预算为精确合计或上限")
    if total > budget or (exact == "exact" and total != budget):
        raise ValueError(f"预算不符，分项合计 {total} 分，要求 {budget} 分")
    lines = [
        "## 预算核对",
        "",
        "| 项目 | 金额（元） | 占预算 |",
        "| --- | ---: | ---: |",
    ]
    for name, value in expenses.items():
        pct = f"{Decimal(value) / budget:.2%}" if budget else "不适用"
        lines.append(f"| {name} | {Decimal(value) / 100:.2f} | {pct} |")
    lines.append(
        f"\n合计 {Decimal(total) / 100:.2f} 元，未分配 {Decimal(budget - total) / 100:.2f} 元。"
    )
    return lines


def schedule_table(brief, plan):
    start, end = (date.fromisoformat(brief[key]) for key in ("start", "end"))
    limit = brief["weeklyLimit"]
    if type(limit) is not int or limit < 1 or end < start:
        raise ValueError("请核对活动窗口和每周篇数上限")
    anchor = brief.get("weekStart", "monday")
    if anchor not in ("monday", "campaign"):
        raise ValueError("周起点必须是 monday 或 campaign")
    first = start - timedelta(days=start.weekday()) if anchor == "monday" else start
    allowed = brief["platforms"]
    if (
        not isinstance(allowed, list)
        or not allowed
        or not isinstance(plan["posts"], list)
        or not plan["posts"]
    ):
        raise ValueError("缺少指定渠道或待核排期")
    counts = Counter()
    entries = []
    for post in plan["posts"]:
        day = date.fromisoformat(post["date"])
        platform = text(post["platform"])
        if not start <= day <= end or platform not in allowed:
            raise ValueError("日期或渠道超出活动范围")
        week = first + timedelta(weeks=(day - first).days // 7)
        counts[week] += 1
        if counts[week] > limit:
            raise ValueError(f"{week} 起的一周超过 {limit} 篇，所有平台合并计数")
        entries.append((day, platform, text(post["stage"]), text(post["title"])))
    if len(set(entries)) != len(entries):
        raise ValueError("重复排期")
    lines = [
        "## 内容矩阵与排期",
        "",
        "| 日期 | 平台 | 阶段 | 选题 |",
        "| --- | --- | --- | --- |",
    ]
    for day, platform, stage, title in sorted(entries):
        lines.append(f"| {day} | {platform} | {stage} | {title} |")
    lines.append("")
    for week, n in sorted(counts.items()):
        lines.append(f"- {week} 起的一周共 {n} 篇，上限 {limit} 篇。")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args()
    try:
        brief, plan = (
            json.loads(
                source_path(p).read_text(encoding="utf-8"), object_pairs_hook=unique
            )
            for p in (args.brief, args.plan)
        )
        if not isinstance(brief, dict) or not isinstance(plan, dict):
            raise ValueError("约束与候选方案须分别为 JSON 对象")
        parts = []
        if "weeklyLimit" in brief or "posts" in plan:
            parts.append(schedule_table(brief, plan))
        if "budgetCents" in brief or "fixedCosts" in brief or "costs" in plan:
            parts.append(budget_table(brief, plan))
        if not parts:
            raise ValueError("没有可核对的预算或排期")
    except (ValueError, TypeError, KeyError, OSError, OverflowError) as error:
        parser.error(f"方案未通过核对，请修订后重试。{error}")
    print("\n\n".join("\n".join(part) for part in parts))


if __name__ == "__main__":
    main()
