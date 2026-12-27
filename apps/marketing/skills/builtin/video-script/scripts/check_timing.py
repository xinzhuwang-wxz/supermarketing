#!/usr/bin/env python3
"""Check supplied narration measurements against reviewed shot windows."""

import argparse
import json
from decimal import Decimal, DecimalException
from pathlib import Path


def seconds(value, label):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{label} 必须为有限的非负 JSON 数字")
    return value


def check_timing(plan):
    if not isinstance(plan, dict):
        raise ValueError("时长方案应为 JSON 对象")
    duration = seconds(plan.get("durationSeconds"), "durationSeconds")
    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ValueError("segments 必须至少包含一个镜头窗口")

    results = []
    previous_end = Decimal(0)
    for index, segment in enumerate(segments, start=1):
        label = f"第 {index} 段"
        if not isinstance(segment, dict):
            raise ValueError(f"{label}必须是 JSON 对象")
        start = seconds(segment.get("start"), f"{label} start")
        end = seconds(segment.get("end"), f"{label} end")
        if start < previous_end or end <= start or end > duration:
            raise ValueError(f"{label}时间窗口为逆序、重叠、零长度或超出目标时长")
        pause = seconds(segment.get("pauseSeconds", Decimal(0)), f"{label} pauseSeconds")
        window = end - start
        if pause > window:
            raise ValueError(f"{label}预留停顿超过时间窗口")

        speech = segment.get("speechSeconds")
        available = window - pause
        remaining = None
        status = "unmeasured"
        if speech is not None:
            speech = seconds(speech, f"{label} speechSeconds")
            remaining = available - speech
            status = "overlong" if speech > available else "fits"

        results.append({
            "segment": index,
            "status": status,
            "gapBeforeSeconds": str(start - previous_end),
            "windowSeconds": str(window),
            "pauseSeconds": str(pause),
            "speechSeconds": None if speech is None else str(speech),
            "remainingSeconds": None if remaining is None else str(remaining),
        })
        previous_end = end

    if previous_end != duration:
        raise ValueError("末段结束时间必须等于目标时长。片尾留白请作为无口播段登记")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="包含目标时长、各段窗口和已审核试读时长的 JSON 文件")
    args = parser.parse_args()
    try:
        plan = json.loads(
            args.plan.read_text(encoding="utf-8"),
            parse_int=Decimal,
            parse_float=Decimal,
            parse_constant=Decimal,
        )
        results = check_timing(plan)
    except (OSError, ValueError, DecimalException) as error:
        print(json.dumps({"status": "invalid", "error": str(error)}, ensure_ascii=False))
        return 1

    statuses = {result["status"] for result in results}
    if "overlong" in statuses:
        status = "overlong"
    elif "unmeasured" in statuses:
        status = "unmeasured"
    else:
        status = "fits"
    print(json.dumps({"status": status, "segments": results}, ensure_ascii=False, indent=2))
    return {"overlong": 1, "unmeasured": 2, "fits": 0}[status]


if __name__ == "__main__":
    raise SystemExit(main())
