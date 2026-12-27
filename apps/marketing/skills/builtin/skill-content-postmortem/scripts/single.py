#!/usr/bin/env python3
"""Calculate descriptive ratios for one post using only its supplied observations."""

import argparse
import json
from datetime import datetime
from pathlib import Path


def required_text(record, name):
    value = record.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少 {name}，补齐来源字段后重试")
    return value.strip()


def analyze(post):
    if not isinstance(post, dict):
        raise ValueError("请输入单条内容 JSON 对象")
    result = {key: required_text(post, key) for key in ("title", "platform", "source")}
    if "goal" in post:
        result["goal"] = required_text(post, "goal")

    window = post.get("window")
    if not isinstance(window, dict):
        raise ValueError("缺少 window，补齐来源中的观察起止时间后重试")
    start, end = (required_text(window, key) for key in ("start", "end"))
    try:
        ordered = datetime.fromisoformat(start) <= datetime.fromisoformat(end)
    except (TypeError, ValueError) as exc:
        raise ValueError("观察窗需使用可比较的 ISO 日期或时间") from exc
    if not ordered:
        raise ValueError("观察窗的结束时间早于开始时间")
    result["window"] = {"start": start, "end": end}

    metrics = post.get("metrics", {})
    if not isinstance(metrics, dict):
        raise ValueError("metrics 必须为按来源指标名填写的 JSON 对象")
    for name, value in metrics.items():
        if not name.strip() or (value is not None and (type(value) is not int or value < 0)):
            raise ValueError(f"指标 {name!r} 必须是非负整数或 null")
    result["metrics"] = metrics

    requests = post.get("ratios", [])
    if not isinstance(requests, list):
        raise ValueError("ratios 必须为包含 numerator 和 denominator 的数组")
    result["ratios"] = []
    for request in requests:
        if not isinstance(request, dict):
            raise ValueError("每项比率必须指定 numerator 和 denominator")
        numerator = required_text(request, "numerator")
        denominator = required_text(request, "denominator")
        if numerator == denominator:
            raise ValueError("请为比率指定不同的分子与分母")
        count, base = metrics.get(numerator), metrics.get(denominator)
        missing = [name for name in (numerator, denominator) if metrics.get(name) is None]
        percent = None
        if not missing and base > 0:
            # Each unit represents one hundredth of a percentage point.
            hundredths, remainder = divmod(count * 10_000, base)
            if remainder * 2 >= base:
                hundredths += 1
            whole, fraction = divmod(hundredths, 100)
            percent = f"{whole}.{fraction:02d}"
        result["ratios"].append({
            "numerator": numerator, "denominator": denominator,
            "numerator_count": count, "denominator_count": base,
            "missing": missing, "percent": percent,
        })
    return result


def render(result):
    lines = [
        f"# 单条内容复盘 · {result['title']}",
        "",
        f"- 平台为 {result['platform']}。",
        f"- 数据来源为 {result['source']}。",
        f"- 观察窗为 {result['window']['start']} 至 {result['window']['end']}。",
    ]
    if "goal" in result:
        lines.append(f"- 目标为 {result['goal']}。")
    lines.extend(["", "## 来源记录", ""])
    for name, value in result["metrics"].items():
        lines.append(f"- {name} · {value if value is not None else '未知'}")
    if not result["metrics"]:
        lines.append("观察窗内的指标尚未提供。")
    lines.extend(["", "## 指定口径核算", ""])
    if not result["ratios"]:
        lines.append("补充要核算的分子与分母后可复算。")
    for ratio in result["ratios"]:
        names = f"{ratio['numerator']} ÷ {ratio['denominator']}"
        if ratio["missing"]:
            missing = "、".join(ratio["missing"])
            lines.append(f"- {names} · 未知。补充同一观察窗内的{missing}后可复算。")
        elif ratio["percent"] is None:
            lines.append(f"- {names} · 分母明确为 0，比率未定义。")
        else:
            lines.append(
                f"- {names} = {ratio['numerator_count']} ÷ "
                f"{ratio['denominator_count']} = {ratio['percent']}%"
            )
    lines.extend([
        "", "## 观察限制", "",
        "以上为单条内容在给定观察窗内的描述性结果。阶段转化需要同一批对象的顺序记录。"
        "判断相对表现需要口径一致的对照，波动来源与因果归因仍待验证。",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = analyze(json.loads(args.input.read_text(encoding="utf-8")))
        if args.output:
            if args.input.resolve() == args.output.resolve():
                raise ValueError("请选择与输入不同的报告路径")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(render(result), encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
