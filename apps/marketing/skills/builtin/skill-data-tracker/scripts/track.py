# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Keep independently scoped point-in-time count series."""
import argparse
import math
import sys
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3


def cmd_sample_report(args) -> None:
    """Render supplied labels and values without inventing observation times."""
    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        metric, samples = payload["metric"], payload["samples"]
        if not isinstance(metric, str) or not metric.strip() or not isinstance(samples, list) or not samples:
            raise ValueError("metric 和 samples 必填")
        for sample in samples:
            if (not isinstance(sample, dict) or not isinstance(sample.get("label"), str)
                    or not sample["label"].strip()):
                raise ValueError("每个样本需提供标签")
            value = sample.get("value")
            if value is not None and (type(value) not in (int, float)
                                      or isinstance(value, float) and not math.isfinite(value)):
                raise ValueError("样本数值必须是有限数值或 null")
            if sample.get("sampled_at") is not None and not isinstance(sample["sampled_at"], str):
                raise ValueError("sampled_at 必须是文本")
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        sys.exit(f"错误：无法读取样本：{error}")

    def cell(value):
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")

    lines = [f"# {cell(metric)}样本内部报告", "", "| 样本标签 | 采样时点 | 数值 | 相邻净变化 | 相对上一样本变化率 |",
             "|---|---|---:|---:|---:|"]
    previous = None
    for index, sample in enumerate(samples):
        value = sample.get("value")
        difference = rate = "—"
        if index and (value is None or previous is None):
            difference = rate = "未知（相邻样本缺值）"
        elif index:
            change = value - previous
            difference = f"{change:+g}" if isinstance(change, float) else f"{change:+d}"
            rate = f"{change / previous * 100:+.2f}%" if previous else "无法计算（上一值为 0）"
        display = "未知" if value is None else (f"{value:g}" if isinstance(value, float) else str(value))
        lines.append(f"| {cell(sample['label'])} | {cell(sample.get('sampled_at') or '未提供')} | "
                     f"{display} | {difference} | {rate} |")
        previous = value
    lines += ["", "相邻净变化是所给数值相减；如为粉丝数，它不等于新关注人数。",
              "本表只描述给定样本，不据此确认长期趋势、原因或未来结果。", ""]
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    report = sub.add_parser("sample-report")
    report.add_argument("--input", required=True)
    report.add_argument("--output", required=True)
    record = sub.add_parser("record")
    for command in (record, sub.add_parser("list")):
        for key in ("platform", "account", "metric", "window"):
            command.add_argument("--" + key, required=True)
    record.add_argument("--at", required=True)
    record.add_argument("--source", required=True)
    record.add_argument("--value", required=True, type=int)
    args = parser.parse_args()
    if args.action == "sample-report":
        return cmd_sample_report(args)
    scope = (args.platform, args.account, args.metric, args.window)
    if not all(s.strip() for s in scope):
        parser.error("blank scope")
    root = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[4])
    path = Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or root / "outputs").expanduser() / "account-tracking.sqlite3"
    query = "SELECT id, at, value, source FROM counts WHERE platform=? AND account=? AND metric=? AND period=?"
    if args.action == "record":
        try:
            stamp = datetime.fromisoformat(args.at)
            if stamp.tzinfo is None:
                raise ValueError
            at = stamp.astimezone(timezone.utc).isoformat()
        except (ValueError, OverflowError):
            parser.error("use a timestamp with an explicit UTC offset")
        if not args.source.strip() or not 0 <= args.value < 2**63:
            parser.error("require source and nonnegative count in range")
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        parser.error("no ledger")
    with sqlite3.connect(path) as db:
        if args.action == "record":
            db.execute("""CREATE TABLE IF NOT EXISTS counts (
                id INTEGER PRIMARY KEY, platform TEXT, account TEXT, metric TEXT, period TEXT,
                at TEXT, value INTEGER, source TEXT, UNIQUE(platform, account, metric, period, at))""")
            db.execute("INSERT INTO counts VALUES(NULL,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                       (*scope, at, args.value, args.source))
            row = db.execute(query + " AND at=?", (*scope, at)).fetchone()
            if row[2:] != (args.value, args.source):
                parser.error("conflicting observation")
            result = {"id": row[0], "at": at}
        else:
            result = []
            previous = None
            for key, at, value, source in db.execute(query + " ORDER BY at", scope):
                result.append(dict(id=key, at=at, value=value, source=source,
                                   delta=None if previous is None else value - previous))
                previous = value
    print(json.dumps(dict(platform=args.platform, account=args.account, metric=args.metric,
                          window=args.window, result=result), ensure_ascii=False))


if __name__ == "__main__":
    main()
