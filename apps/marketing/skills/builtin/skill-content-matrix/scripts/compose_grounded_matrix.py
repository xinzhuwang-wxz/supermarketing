#!/usr/bin/env python3
"""Compose an editorial matrix from an independently reviewed set of cards."""
import argparse
import json
import re
import sys
from pathlib import Path

from check_matrix import check

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import source_path, delivery_path  # noqa: E402


def line(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
        raise ValueError(f"{label} 须为单行非空文本")
    return value


def index(items, label, fields):
    if not isinstance(items, list):
        raise ValueError(f"{label} 须为数组")
    by_id = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"{label} 中的条目须为对象")
        key = line(item.get("id"), f"{label}.id")
        if key in by_id:
            raise ValueError(f"{label} 中的 ID 重复：{key}")
        for field in fields:
            line(item.get(field), f"{label}.{key}.{field}")
        by_id[key] = item
    return by_id


def read_reviewed(reviewed):
    if not isinstance(reviewed, dict):
        raise ValueError("已核素材须为对象")
    line(reviewed.get("subject"), "subject")
    accounts = index(reviewed.get("accounts"), "accounts", ("account_id", "label"))
    if len({item["account_id"] for item in accounts.values()}) != len(accounts):
        raise ValueError("账号标识重复")
    evidence = index(reviewed.get("evidence"), "evidence", ("kind", "source", "text"))
    gaps = index(reviewed.get("gaps"), "gaps", ("missing", "next_step"))
    cards = index(reviewed.get("cards"), "cards", ("title", "account", "audience", "format"))
    slots = reviewed.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError("slots 须为非空周数组")
    for week in slots:
        if not isinstance(week, list) or not week:
            raise ValueError("每周须有至少一个账号槽")
        for account in week:
            if line(account, "slot account") not in accounts:
                raise ValueError(f"未登记的账号槽：{account}")

    for key, card in cards.items():
        if card["account"] not in accounts:
            raise ValueError(f"选题 {key} 的账号未登记")
        for field, items in (("evidence", evidence), ("gaps", gaps)):
            refs = card.get(field)
            if not isinstance(refs, list):
                raise ValueError(f"选题 {key} 的 {field} 须为 ID 数组")
            seen = set()
            for ref in refs:
                if line(ref, field) not in items or ref in seen:
                    raise ValueError(f"选题 {key} 的 {field} 缺少对应条目或重复：{ref}")
                seen.add(ref)
        if not card["evidence"] and not card["gaps"]:
            raise ValueError(f"选题 {key} 缺少已核材料或补拍项")
    if not check({"cells": list(cards.values())}, open_questions=True)["ok"]:
        raise ValueError("已核选题标题未通过问句或序号形式检查")
    return accounts, evidence, gaps, cards, slots


def compose(reviewed, plan):
    accounts, evidence, gaps, cards, slots = read_reviewed(reviewed)
    if not isinstance(plan, dict) or set(plan) != {"weeks"} or not isinstance(plan["weeks"], list):
        raise ValueError("编排须为仅含 weeks 的对象；各周仅提供已核选题 ID")
    if len(plan["weeks"]) != len(slots):
        raise ValueError(f"编排须包含 {len(slots)} 周")

    selected_ids = set()
    selected_titles = set()
    rows = []
    for week_number, (week, expected) in enumerate(zip(plan["weeks"], slots), 1):
        if not isinstance(week, list) or len(week) != len(expected):
            raise ValueError(f"第 {week_number} 周须有 {len(expected)} 条")
        for slot, (key, account) in enumerate(zip(week, expected), 1):
            position = f"第 {week_number} 周第 {slot} 条"
            if line(key, position) not in cards:
                raise ValueError(f"{position} 未使用已核选题 ID：{key}")
            card = cards[key]
            title_key = card["title"].strip()
            if key in selected_ids or title_key in selected_titles:
                raise ValueError(f"{position} 的选题重复：{key}")
            if card["account"] != account:
                raise ValueError(f"{position} 须属于账号 {account}")
            selected_ids.add(key)
            selected_titles.add(title_key)
            rows.append({
                "week": week_number,
                "slot": slot,
                "card_id": key,
                "title": card["title"],
                "account": accounts[account],
                "audience": card["audience"],
                "format": card["format"],
                "evidence": [evidence[ref] for ref in card["evidence"]],
                "gaps": [gaps[ref] for ref in card["gaps"]],
            })
    return {"subject": reviewed["subject"], "rows": rows}


def markdown(report):
    def cell(value):
        return re.sub(r"([\\|`*_\[\]<>])", r"\\\1", value)

    rows = [
        f"# {cell(report['subject'])} · 选题矩阵",
        "",
        "| 周 | 条 | 标题 | 账号 | 目标读者 | 表达形式 | 已核材料 | 待补素材 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["rows"]:
        account = row["account"]
        evidence = [
            f"{item['kind']} · {item['source']} · {item['text']}"
            for item in row["evidence"]
        ]
        gaps = [f"{item['missing']}。{item['next_step']}" for item in row["gaps"]]
        values = (
            str(row["week"]), str(row["slot"]), row["title"],
            f"{account['id']} · {account['label']}（{account['account_id']}）",
            row["audience"], row["format"],
            "；".join(evidence) or "暂无已核材料",
            "；".join(gaps) or "无",
        )
        rows.append("| " + " | ".join(map(cell, values)) + " |")
    return "\n".join(rows) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewed", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        args.reviewed = source_path(args.reviewed)
        args.plan = source_path(args.plan)
        reviewed = json.loads(args.reviewed.read_text(encoding="utf-8"))
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        report = compose(reviewed, plan)
        # Write a new artifact only after validating the entire plan.
        with delivery_path(args.output).open("x", encoding="utf-8") as output:
            output.write(markdown(report))
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **report}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
