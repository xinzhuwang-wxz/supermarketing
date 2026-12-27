"""Build the public skill index from the same declarations as the application."""

import argparse
from collections import Counter
from pathlib import Path
import re
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "apps" / "marketing"
sys.path.insert(0, str(APP))

from easel.generation_capabilities import catalog  # noqa: E402

SECTIONS = {
    "discover": "发现与研究",
    "plan": "内容策划",
    "produce": "撰写与制作",
    "publish": "交付与渠道",
    "attribute": "数据与复盘",
    "general": "通用工具",
}
LABELS = {
    "operations": "操作记录",
    "staged": "分阶段交付",
    "delivery": "成品交付",
    "report": "报告",
}
NAMES = {
    "ai-image-gen": "图片生成",
    "skill-toutiao-publisher": "今日头条图文交接",
    "skill-zhihu-answer": "知乎回答",
    "multi-voice-dubbing": "多角色配音",
    "novel-writer": "小说与连载",
    "skill-campaign-planner": "营销活动策划",
}


def clean(value):
    return value.replace("|", "／").strip()


def render():
    skills = catalog(APP / "skills")
    names = {item["name"] for item in skills}
    expected = {f.parent.name for f in (APP / "skills/builtin").glob("*/SKILL.md")}
    if not names or names != expected or len(names) != len(skills):
        raise ValueError("The installed catalog and local skill declarations differ")
    counts = Counter(item["layer"] for item in skills)
    if not counts.keys() <= SECTIONS.keys():
        raise ValueError("Unknown skill category")
    result = ["# 通用技能", "",
              f"从随包声明读取 {len(skills)} 项。点击名称看输入、动作与交付条件。模型、浏览器、素材或平台授权按每项要求单独配置。",
              "", "手工交接、操作保存和平台发表分别核对。请先看[渠道与权限](channels.md)，再执行需要账号的任务。",
              "", "运行 `apps/marketing/.venv/bin/python -B tools/skills.py --check` 可核对本页与当前目录。"]
    for section, label in SECTIONS.items():
        result.extend(["", f"## {label}（{counts[section]}）", "",
                       "| 技能 | 核对方式 | 交付对象 |", "| --- | --- | --- |"])
        for item in skills:
            if item["layer"] != section:
                continue
            name = item["name"]
            path = APP / "skills/builtin" / name / "SKILL.md"
            title = re.search(r"^# (.+)$", path.read_text(encoding="utf-8"), re.M)
            readable = NAMES.get(name) or (title[1].split("（")[0] if title else name)
            result.append(f"| [{clean(readable)}](../{quote(path.relative_to(ROOT).as_posix())}) "
                          f"| {LABELS[item['mode']]} | {clean(item['output'])} |")
    return "\n".join(result) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    target = ROOT / "docs" / "skills.md"
    body = render()
    if options.check:
        if not target.exists() or target.read_text(encoding="utf-8") != body:
            raise SystemExit("Regenerate docs/skills.md with tools/skills.py")
        print("Skill index matches the installed catalog")
    else:
        target.write_text(body, encoding="utf-8")
