"""Read a consistent view of an optional business ledger without initializing it."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3


@contextmanager
def ledger(path: Path, table: str):
    """An unused ledger is empty. Never create or migrate tables for a query."""
    if not path.is_file():
        yield None
        return
    if path.is_symlink():
        raise ValueError("Unexpected ledger link")
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        yield db if exists else None
