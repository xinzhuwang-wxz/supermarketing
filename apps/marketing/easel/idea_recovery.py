"""Carry only deletion evidence and consumed topic commands across a common-cut rollback."""

from contextlib import closing
import sqlite3

from .idea_records import (
    IdeaError, IdeaRecords, command_entries, reserve_commands, reserve_retirement, retirement,
)
from .marketing_signals import preserve_campaign_owner, signal_database
from .recovery_fence import archive_entry, valid_digest

TOPICS = "outputs/_ideas.json"
SIGNALS = "operations/signals.sqlite3"


def evidence(tree):
    return [tree.get(TOPICS), tree.get(SIGNALS)] if TOPICS in tree else None


def _object(archive, sha):
    from .recovery import digest

    if not valid_digest(sha):
        raise ValueError("选题恢复需要完整的选题清单和对应退役记录，请核对原归档")
    path = archive_entry(archive, f"objects/{sha}")
    if not path.is_file() or digest(path) != sha:
        raise ValueError("选题恢复依据缺失或摘要不符，请核对后续切点的选题清单和活动账本")
    return path


def _topics(archive, tree):
    if TOPICS not in tree:
        return {}
    items = IdeaRecords(_object(archive, tree[TOPICS]), archive, None).read()
    indexed = {row["id"]: row for row in items}
    if len(items) != len(indexed) or not all(isinstance(k, str) and k for k in indexed):
        raise ValueError("选题编号重复或缺失，请核对原归档")
    return indexed


def _ledger(archive, tree):
    if SIGNALS not in tree:
        return {}, {}, {}
    path = _object(archive, tree[SIGNALS])
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}

        def records(name):
            if name not in tables:
                return {}
            return {row[0]: row for row in db.execute(f"SELECT * FROM {name}")}

        return records("retired_idea_record"), records("retired_idea_command"), records("recovery_idea_command")


def _merge(commands, entries):
    for entry in entries:
        if not valid_digest(entry[0]) or commands.setdefault(entry[0], entry) != entry:
            raise ValueError("选题请求归属或版本冲突，请核对原请求及各切点的操作记录")


def project(archive, tree, latest, *, stage=None):
    """The latest cut is cumulative. Never consult a live source or import newer topic content."""
    from .recovery import write_json

    if evidence(tree) == evidence(latest):
        return {}
    try:
        original = _topics(archive, tree)
        if TOPICS not in latest:
            raise ValueError("后续切点缺少选题清单，请找回原文件并确认删除记录后再恢复")
        current = _topics(archive, latest)
        records, retired, held = _ledger(archive, latest)
        previous, used, reserved = _ledger(archive, tree)
        known = {}
        _merge(known, used.values())
        _merge(known, reserved.values())
        for row in original.values():
            _merge(known, command_entries(row))
        new = {}
        _merge(new, held.values())
        _merge(new, retired.values())
        for row in current.values():
            _merge(new, command_entries(row))
        for token in known.keys() & new.keys():
            if known[token] != new[token]:
                raise ValueError("同一选题请求在两个切点指向不同操作，请核对原记录")

        removed = []
        for key, row in original.items():
            if key in current:
                if retirement(row)[1] != retirement(current[key])[1]:
                    raise ValueError("选题编号对应的创建时间已变化，请核对原选题身份")
                continue
            _, created, account, revision = retirement(row)
            proof = records.get(key)
            commands = list(command_entries(row))
            # Legacy cuts may only have command keys. Match all original receipts, never a title.
            matching_delete = any(v[1:4] == (key, "delete", account) and v[5] >= revision
                                  for v in retired.values()) if not proof and not commands else False
            if (not proof and not commands and not matching_delete
                    or proof and (proof[1] != created or account and proof[2] != account or proof[3] < revision)
                    or any(retired.get(entry[0]) != entry for entry in commands)):
                raise ValueError("后续清单缺少原选题，退役证据不足，请核对选题编号、版本和删除回执")
            removed.append(row)

        # A reserved deletion whose file replacement was interrupted must not delete a live topic.
        confirmed = [v for v in retired.values() if v[1] not in current and v[0] not in used]
        confirmed_tokens = {v[0] for v in confirmed}
        outside = [v for k, v in new.items() if k not in known and k not in confirmed_tokens]
        tombstones = [v for k, v in records.items() if k not in current and previous.get(k) != v]
        if stage is not None and (removed or confirmed or outside or tombstones):
            with signal_database(stage / "operations") as db:
                for row in removed:
                    account = records[row["id"]][2] if row["id"] in records else row.get("accountId", "")
                    preserve_campaign_owner(db, {"id": row["id"], "accountId": account})
                for entry in tombstones:
                    reserve_retirement(db, entry)
                if confirmed:
                    reserve_commands(db, confirmed)
                if outside:
                    reserve_commands(db, outside, outside_cut=True)
            # A cut before the first topic has an empty list. Keep it explicit so later
            # backups can distinguish that state from a disconnected topic file.
            if removed or TOPICS not in tree:
                write_json(stage / TOPICS, [row for k, row in original.items() if k in current])
        return {"removed": len(removed), "retiredRequests": len(confirmed), "reservedRequests": len(outside)}
    except (IdeaError, sqlite3.Error, KeyError, TypeError, IndexError) as exc:
        raise ValueError("选题恢复依据不完整，请核对原选题清单、活动归属与请求记录") from exc
