#!/usr/bin/env python3
"""Write a short internal plan from confirmed requirements and sourced drafts."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
from hashlib import sha256
import json
from os import link
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

checker = spec_from_file_location(
    "brief_plan_evidence", Path(__file__).resolve().parents[2] / "copywriting/scripts/check_evidence.py",
)
evidence = module_from_spec(checker)
checker.loader.exec_module(evidence)


def parse_json(raw):
    def unique(pairs):
        items = {}
        for key, value in pairs:
            if key in items:
                raise ValueError(f"JSON 字段重复：{key}")
            items[key] = value
        return items

    return json.loads(raw, object_pairs_hook=unique)


def fields(value, required, label):
    if not isinstance(value, dict) or set(value) != set(required):
        raise ValueError(f"{label}须包含且仅包含 " + "、".join(required))


def text(value, label, *, multiline=False):
    if not isinstance(value, str) or not value.strip() or (not multiline and len(value.splitlines()) != 1):
        raise ValueError(f"{label}须为有效文字")
    return value


def integer(value, minimum, label):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label}须为大于或等于 {minimum} 的整数")
    return value


def compose(requirements, drafts, brief):
    fields(requirements, ("subject", "weeks", "postsPerWeek", "budgetCny", "slots"), "确认计划")
    subject = text(requirements["subject"], "主题")
    weeks = integer(requirements["weeks"], 1, "周数")
    frequency = integer(requirements["postsPerWeek"], 1, "每周稿件数")
    budget = integer(requirements["budgetCny"], 0, "预算")
    slots = requirements["slots"]
    if not isinstance(slots, list) or len(slots) != weeks * frequency:
        raise ValueError("确认的稿件槽数量须与周数和频次一致")
    text(brief, "原始需求", multiline=True)
    if not isinstance(drafts, dict) or len(drafts) != len(slots):
        raise ValueError("每个确认的稿件槽须匹配一份草稿")

    lines = [
        "# " + subject,
        "",
        f"内部待审方案。共 {weeks} 周，每周 {frequency} 条，预算 {budget} 元。",
    ]
    seen_ids = set()
    seen_titles = set()
    seen_bodies = set()
    for index, slot in enumerate(slots):
        fields(slot, ("id", "topic", "metric", "windowDays", "dedupUnit"), "确认稿件槽")
        key = text(slot["id"], "稿件槽 ID")
        if key in seen_ids or key not in drafts:
            raise ValueError(f"稿件槽 ID 重复或缺少草稿：{key}")
        seen_ids.add(key)
        topic = text(slot["topic"], f"{key} 主题")
        metric = text(slot["metric"], f"{key} 指标")
        days = integer(slot["windowDays"], 1, f"{key} 观察天数")
        unit = text(slot["dedupUnit"], f"{key} 去重单位")
        draft = drafts[key]
        fields(draft, ("title", "body", "segments"), f"{key} 草稿")
        title = text(draft["title"], f"{key} 标题")
        body = text(draft["body"], f"{key} 正文", multiline=True)
        if title.strip() in seen_titles or body.strip() in seen_bodies:
            raise ValueError(f"各篇标题和正文须独立：{key}")
        seen_titles.add(title.strip())
        seen_bodies.add(body.strip())
        errors = evidence.check(f"{title}\n{body}", {"brief": brief}, draft["segments"])
        if errors:
            raise ValueError(f"{key} 证据核对失败：" + " ".join(errors))
        week, position = divmod(index, frequency)
        lines.extend([
            "",
            f"## 第 {week + 1} 周 · 第 {position + 1} 条 · {topic}",
            "",
            "**标题**",
            "> " + title,
            "",
            "**正文**",
            *("> " + line for line in body.splitlines()),
            "",
            f"**唯一指标** {metric}。",
            f"如获准发布，从该篇发布时点起算 {days} 天，同一{unit}仅计一次。",
        ])
    return "\n".join(lines) + "\n"


def publish_plan(output, body):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".brief-plan-", dir=output.parent) as directory:
        staged = Path(directory) / "plan.md"
        staged.write_bytes(body)
        link(staged, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", required=True, type=Path)
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--drafts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        body = compose(parse_json(args.requirements.read_text(encoding="utf-8")),
                       parse_json(args.drafts.read_text(encoding="utf-8")),
                       args.brief.read_text(encoding="utf-8")).encode("utf-8")
        publish_plan(args.output, body)
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "ok": True, "status": "draft", "output": str(args.output),
        "sha256": sha256(body).hexdigest(), "editorReview": "required",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
