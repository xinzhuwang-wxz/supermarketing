#!/usr/bin/env python3
"""Render an outline from an independently reviewed source and an ID-only plan."""

import argparse
import json
import re
import sys
from pathlib import Path
from tempfile import mkdtemp

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import source_path, OUTPUTS_DIR, validate_output_path  # noqa: E402

EVIDENCE_LABELS = {
    "observation": "可见事实",
    "source_record": "来源记录",
    "simulated_interview": "模拟访谈",
    "editorial_copy": "已审编辑文案",
}


def unique_object(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"JSON 字段重复：{key}")
        fields[key] = value
    return fields


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def fields(value, required, label):
    if not isinstance(value, dict) or value.keys() != set(required.split()):
        raise ValueError(f"{label} 必须且只能包含字段：{required}")
    return value


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 必须为非空文本")
    return value


def entries(value, required, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} 必须为列表")
    indexed = {}
    for entry in value:
        fields(entry, required, label)
        entry_id = entry["id"]
        if not isinstance(entry_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", entry_id):
            raise ValueError(f"{label} 含非法 ID")
        if entry_id in indexed:
            raise ValueError(f"{label} 含重复 ID：{entry_id}")
        indexed[entry_id] = entry
    return indexed


def require_all(ids, available, label):
    if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
        raise ValueError(f"{label} 必须为 ID 列表")
    if len(ids) != len(available) or set(ids) != available.keys():
        raise ValueError(f"{label} 必须各引用一次本节对应类型的全部 ID")


def literal(value):
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", value)), default=0))
    return f"{fence}text\n{value}\n{fence}"


def render_outline(source, plan):
    spoken_sections = [
        (source_key, plan_key, label, title)
        for source_key, plan_key, label, title in (
            ("openings", "opening_ids", "已审口播开头", "版开头"),
            ("readings", "reading_ids", "已审完整口播稿", "完整稿"),
        )
        if isinstance(source, dict) and source_key in source
    ]
    fields(source, " ".join(["subject", "sections", *(key for key, _, _, _ in spoken_sections)]), "已核材料")
    subject = text(source["subject"], "主题")
    sections = entries(source["sections"], "id title evidence gaps", "已核章节")
    if not sections:
        raise ValueError("已核材料须包含至少一个章节")
    fields(plan, " ".join(["sections", *(key for _, key, _, _ in spoken_sections)]), "计划")
    planned = entries(plan["sections"], "id evidence_ids gap_ids", "计划章节")
    require_all(list(planned), sections, "计划章节")

    lines = [
        "# 文章大纲",
        literal(subject),
        "依据为已给的审核材料。搜索结果及竞品观察未核验。",
    ]
    for number, (section_id, choices) in enumerate(planned.items(), 1):
        section = sections[section_id]
        evidence = entries(section["evidence"], "id kind source text", f"{section_id} 证据")
        gaps = entries(section["gaps"], "id action missing blocked_claim next_step", f"{section_id} 缺料")
        if not evidence and not gaps:
            raise ValueError(f"{section_id} 至少需要一条证据或缺料")
        if evidence.keys() & gaps.keys():
            raise ValueError(f"{section_id} 的证据与缺料 ID 冲突")
        require_all(choices["evidence_ids"], evidence, f"{section_id} 证据")
        require_all(choices["gap_ids"], gaps, f"{section_id} 缺料")

        lines.extend((f"## 第 {number} 节 · {section_id}", literal(text(section["title"], "章节标题"))))
        for evidence_id in choices["evidence_ids"]:
            entry = evidence[evidence_id]
            kind = entry["kind"]
            if not isinstance(kind, str) or kind not in EVIDENCE_LABELS:
                raise ValueError(f"{section_id}/{evidence_id} 含无效证据分类")
            lines.extend((
                f"### {EVIDENCE_LABELS[kind]} · {evidence_id}",
                "素材来源",
                literal(text(entry["source"], "素材来源")),
                literal(text(entry["text"], "证据原文")),
            ))
        for gap_id in choices["gap_ids"]:
            gap = gaps[gap_id]
            lines.append(f"### 缺料 · {gap_id}")
            for key, label in (
                ("action", "待核动作"),
                ("missing", "缺少材料"),
                ("blocked_claim", "当前无法判断"),
                ("next_step", "下一步补采"),
            ):
                lines.extend((label, literal(text(gap[key], label))))

    for source_key, plan_key, label, title in spoken_sections:
        scripts = entries(source[source_key], "id seconds source text", label)
        if not scripts:
            raise ValueError(f"{label}不得为空")
        require_all(plan[plan_key], scripts, "口播计划")
        lines.append(f"## {label}")
        for item_id in plan[plan_key]:
            entry = scripts[item_id]
            seconds = entry["seconds"]
            if type(seconds) is not int or not 1 <= seconds <= 600:
                raise ValueError(f"{item_id} 须提供 1 至 600 秒的整数版长")
            script = text(entry["text"], label)
            if not re.search(r'[。！？.!?]["’”」』）)]*$', script.rstrip()):
                raise ValueError(f"{item_id} 的{label}须以完整句子结束")
            lines.extend((
                f"### {seconds} 秒{title} · {item_id}",
                "稿件来源",
                literal(text(entry["source"], "口播来源")),
                literal(script),
            ))
    return "\n\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="按 ID 计划从已核材料生成文章大纲")
    parser.add_argument("source", type=Path, help="独立审核通过的材料 JSON")
    parser.add_argument("plan", type=Path, help="仅包含 ID 的计划 JSON")
    args = parser.parse_args()
    try:
        args.source = source_path(args.source)
        args.plan = source_path(args.plan)
        outline = render_outline(read_json(args.source), read_json(args.plan))
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix="文章大纲-", dir=OUTPUTS_DIR))
        target = validate_output_path(folder / "outline.md")
        target.write_text(outline, encoding="utf-8")
    except (ValueError, OSError) as error:
        parser.exit(1, f"错误：{error}\n")
    print(json.dumps({"file": target.relative_to(OUTPUTS_DIR.resolve()).as_posix()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
