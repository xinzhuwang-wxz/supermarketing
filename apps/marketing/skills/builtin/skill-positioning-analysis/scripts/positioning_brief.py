"""Render a limited-evidence positioning brief from separately reviewed inputs."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import source_path, delivery_path  # noqa: E402


def load_object(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 应为 JSON 对象")
    return value


def line(value, field):
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
        raise ValueError(f"{field} 必须为非空单行文本")
    return value.strip()


def render(source, plan):
    context = line(source.get("scope"), "样本性质与范围")
    subject = line(source.get("subject"), "分析对象")
    passages = source.get("passages")
    if not isinstance(passages, dict) or not passages:
        raise ValueError("缺少已核原文片段")
    for key, passage in passages.items():
        if not isinstance(passage, dict):
            raise ValueError(f"片段 {key} 须包含出处和原文")
        line(passage.get("source"), f"{key} 出处")
        line(passage.get("text"), f"{key} 原文")
    observations = plan.get("observations")
    if not isinstance(observations, list) or not observations:
        raise ValueError("缺少用于定位假设的片段引用")
    references = []
    for item in observations:
        if not isinstance(item, dict):
            raise ValueError("片段引用须填入编号和原文")
        ref = line(item.get("id"), "片段编号")
        if ref not in passages:
            raise ValueError(f"未知片段 {ref}")
        quote = line(item.get("text"), f"{ref} 引文")
        if quote != passages[ref]["text"]:
            raise ValueError(f"{ref} 引文与原文不一致")
        references.append(f"- {ref} · {passages[ref]['source']} · 「{quote}」")
    audience = line(plan.get("audience"), "候选人群")
    occasion = line(plan.get("occasion"), "候选场景")
    value = line(plan.get("value"), "拟提供价值")
    role = line(plan.get("role"), "候选角色")
    days = plan.get("window_days")
    if type(days) is not int or days < 1:
        raise ValueError("观察窗须给正整数天数")
    action = line(plan.get("action"), "收集动作")
    return "\n".join([
        f"# {subject} · 内部差异化定位简报", "",
        f"样本性质与范围 · {context}", "",
        "## 赛道共性与定位坐标", "",
        "### 片段原文", "",
        *references, "",
        "赛道共性、竞品真实定位及其受众、需求、服务能力和经营效果均待核实。现有片段仅用于内容主题对照，不据此给品牌坐标或认定市场空白。", "",
        "## 差异化假设与一句话定位", "",
        f"- 候选人群 · {audience}",
        f"- 候选场景 · {occasion}",
        f"- 拟提供价值 · {value}",
        f"- 待验证的一句话定位 · 为{audience}在{occasion}提供{value}的{role}。", "",
        "## 落地与首次观察", "",
        f"- 收集动作 · {action}",
        f"- 建议观察窗 · 从经负责人确认的首个采集日当地时间 00:00 起，连续 {days} 个自然日，至第 {days + 1} 日 00:00 截止。未确认启动日期，暂无观察记录。",
        "- 单位 · 每次有效提交记 1 份；每份中的每个不同选项记 1 次，分开汇总。不同提交中的相同选项分别计数。",
        "- 去重 · 每次提交以渠道生成的唯一提交编号记录，重复传输的同一编号保留首份有效记录。没有稳定编号的记录单列待核；不同编号可能来自同一人，本轮不汇总独立人数。",
        "- 口径 · 仅报提交份数和选项次数。受邀分母、历史基线和可比对照未知，首轮不算比例或设达标阈值。目标身份由自述记录，同步保留未回答项。", "",
        "## 风险与成本", "",
        "- 回应来自自愿提交；提交计数不能代表整体人群偏好、需求或购买。",
        "- 人工与现金成本待评估。先记录准备、编辑、整理和回访工时及所需物料、工具费用，再判断是否值得推进。", "",
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="已存在目录内的新 Markdown 文件；省略则输出至 stdout")
    args = parser.parse_args()
    try:
        args.source = source_path(args.source)
        args.plan = source_path(args.plan)
        report = render(load_object(args.source), load_object(args.plan))
        if args.output:
            with delivery_path(args.output).open("x", encoding="utf-8") as stream:
                stream.write(report)
        else:
            sys.stdout.write(report)
    except (OSError, ValueError) as error:
        parser.exit(1, f"定位简报未交付 · {error}\n")


if __name__ == "__main__":
    main()
