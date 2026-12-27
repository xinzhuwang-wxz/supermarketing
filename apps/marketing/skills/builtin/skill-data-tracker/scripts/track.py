# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Keep independently scoped point-in-time count series."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    record = sub.add_parser("record")
    for command in (record, sub.add_parser("list")):
        for key in ("platform", "account", "metric", "window"):
            command.add_argument("--" + key, required=True)
    record.add_argument("--at", required=True)
    record.add_argument("--source", required=True)
    record.add_argument("--value", required=True, type=int)
    args = parser.parse_args()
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
