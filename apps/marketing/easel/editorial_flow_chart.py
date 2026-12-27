"""Read one count series at a time from a supplied excerpt. Never combine separate claims."""

from __future__ import annotations

import re

from .editorial_flow_runtime import require

_PERIOD = (
    r"[0-9]{4}年(?:[0-9]{1,2}月(?:[0-9]{1,2}日)?|第?[一二三四1-4]季度|[上下]半年)?"
    r"|[上本下这]周|[上本下]月|[今去明]年|[今昨明]天|[0-9]{1,2}月(?:[0-9]{1,2}日)?"
)
_COUNT = r"(0|[1-9][0-9]{0,14})\s*([\u4e00-\u9fff]{1,4})"
_BASE = re.compile(
    rf"(?:截至)?({_PERIOD})\s*(?:[，,：:]\s*)?"
    rf"(?:样本(?:量|数)?|总数|总计|合计|共计|共|开放|调查|参与|收到|累计|总额)"
    rf"\s*(?:[为有共:：]\s*)?{_COUNT}"
)
_POINT = re.compile(rf"(?:其中)?([\u4e00-\u9fffA-Za-z]{{1,20}}?)\s*(?:[为有:：]\s*)?{_COUNT}")
_SEPARATOR = re.compile(r"[，,、：:]")
_SENTENCE = re.compile(r"[。；;！？!?\r\n]")


def series(text):
    """Return complete, contiguous rows anchored to an explicit period and total."""
    found = []
    for sentence in _SENTENCE.split(text):
        sentence = sentence.strip()
        header = _BASE.match(sentence)
        if not header or not _SEPARATOR.match(sentence, header.end()):
            continue
        period, total, unit = header.groups()
        denominator = int(total)
        # Normalize compound labels to their counter before comparing subgroup units.
        if unit == "个名额":
            unit = "个"
        points = {}
        for part in re.split(r"[，,、]", sentence[header.end() + 1 :]):
            item = _POINT.fullmatch(part.strip())
            if not item:
                break
            label, raw, measure = item.groups()
            value = int(raw)
            if measure != unit or value > denominator or re.match(_PERIOD, label):
                break
            if label in points:
                points.clear()
                break
            points[label] = value
        if points and denominator:
            found.append(
                dict(
                    period=period,
                    unit=unit,
                    denominator=denominator,
                    points=[dict(label=label, value=value) for label, value in points.items()],
                )
            )
    return found


def chart_source(chart, sources):
    """Used before writing or calling a model and again at the final media handoff."""
    require(isinstance(chart, dict), "请从原文重新选择图表")
    index = chart.get("source")
    require(type(index) is int and 0 <= index < len(sources), "图表缺少来源")
    source = sources[index]
    require(isinstance(source.get("text"), str) and not source.get("withdrawn"), "图表原文不可用")
    points = chart.get("points")
    require(
        type(chart.get("denominator")) is int
        and isinstance(points, list)
        and 1 <= len(points) <= 12
        and all(
            isinstance(p, dict) and isinstance(p.get("label"), str) and type(p.get("value")) is int
            for p in points
        )
        and len({p["label"] for p in points}) == len(points),
        "图表需要总数和 1 至 12 个不同项目的整数值",
    )
    for row in series(source["text"]):
        if all(row[k] == chart.get(k) for k in ("period", "unit", "denominator")):
            values = {p["label"]: p["value"] for p in row["points"]}
            if all(values.get(p["label"]) == p["value"] for p in points):
                return source
    raise ValueError("图表与原文中的时段、总数或分项不符，请重新选择图表或移除")
