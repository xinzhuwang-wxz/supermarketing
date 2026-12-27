# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Local publication references. A record is not a platform receipt."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    lookup = sub.add_parser("lookup")
    lookup.add_argument("--operation-id", required=True)
    record = sub.add_parser("record")
    record.add_argument("--operation-id")
    record.add_argument("--platform", required=True)
    record.add_argument("--title", required=True)
    record.add_argument("--skill-source", default="")
    record.add_argument("--url", default="")
    record.add_argument("--type", default="")
    record.add_argument("--tags", default="")
    record.add_argument("--profile", default="")
    fields = vars(parser.parse_args())
    action = fields.pop("action")
    op = fields.pop("operation_id") or uuid4().hex
    if not op.strip() or any(not fields[k].strip() for k in ("platform", "title") if k in fields):
        parser.error("blank identifier, title or platform")
    root = Path(os.environ.get("EASEL_ROOT") or Path(__file__).resolve().parents[4])
    path = Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or root / "outputs").expanduser() / "publish-log.sqlite3"
    if action == "lookup" and not path.is_file():
        parser.error("no ledger")
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        if action == "record":
            db.execute("CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, recorded TEXT, payload TEXT)")
            db.execute("INSERT INTO entries VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                       (op, datetime.now(timezone.utc).isoformat(), json.dumps(fields, sort_keys=True)))
        row = db.execute("SELECT recorded, payload FROM entries WHERE id=?", (op,)).fetchone()
        if row is None:
            parser.error("unknown operation")
        original = json.loads(row[1])
        if action == "record" and fields != original:
            parser.error("operation already recorded with different content")
    print(json.dumps(dict(operation_id=op, recorded_at=row[0], version=1, **original), ensure_ascii=False))


if __name__ == "__main__":
    main()
