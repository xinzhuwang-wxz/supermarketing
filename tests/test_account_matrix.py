from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from supermarketing.account_matrix import snapshot


def test_snapshot_during_catalog_initialization(tmp_path):
    directory = SimpleNamespace(root=tmp_path)
    empty = snapshot(directory, offset=2)
    catalog = tmp_path / "accounts.sqlite3"
    with closing(sqlite3.connect(catalog)) as writer:
        writer.execute("BEGIN")
        writer.execute("CREATE TABLE account (id TEXT, platform TEXT, name TEXT)")
        writer.execute("INSERT INTO account VALUES (?, ?, ?)", ("a", "x", "Account A"))
        assert catalog.is_file()
        assert snapshot(directory, offset=2) == empty
        writer.commit()

    page = snapshot(directory)
    assert page["total"] == 1
    assert page["accounts"] == [{"id": "a", "platform": "x", "name": "Account A"}]


def test_snapshot_rejects_nonempty_catalog_without_accounts(tmp_path):
    directory = SimpleNamespace(root=tmp_path)
    with closing(sqlite3.connect(tmp_path / "accounts.sqlite3")) as writer:
        writer.execute("CREATE TABLE unrelated (id TEXT)")
    with closing(sqlite3.connect(tmp_path / "signals.sqlite3")) as writer:
        writer.execute("CREATE TABLE account (id TEXT, platform TEXT, name TEXT)")

    with pytest.raises(sqlite3.OperationalError, match=r"no such table: main\.account"):
        snapshot(directory)
