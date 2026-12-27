"""Local annotation search. The cache holds candidate IDs, never grants or text."""

from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock
from unicodedata import normalize
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

METHOD = "annotation-bigram-v1"
# Bounded, process-local. Different workspaces and restored snapshots are keyed
# by their actual evidence, not a timestamp or a row count.
_indexes = OrderedDict()
_lock = Lock()
_MAX_CHARS = 32768
_MAX_ENTRIES = 1024
_MAX_POSTINGS = 65536


TRIAL = "annotation-character-v2"


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commandId: UUID
    accountId: UUID
    bindingGeneration: int = Field(ge=0)
    expected: int = Field(ge=0)
    enable: bool


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS asset_index_choice(
        command TEXT PRIMARY KEY, account TEXT, generation INTEGER, revision INTEGER,
        enabled INTEGER, expires INTEGER, UNIQUE(account,generation,revision))""")


def choice(db, account, generation):
    row = db.execute(
        """SELECT revision,enabled AND expires > unixepoch(),expires FROM asset_index_choice
        WHERE account=? AND generation=? ORDER BY revision DESC LIMIT 1""",
        (account, generation),
    ).fetchone()
    return dict(method=TRIAL if row and row[1] else METHOD,
                revision=row[0] if row else 0, expires=row[2] if row and row[1] else None)


def change(db, account, generation, command):
    previous = db.execute(
        "SELECT account,generation,revision,enabled FROM asset_index_choice WHERE command=?",
        (str(command.commandId),),
    ).fetchone()
    if previous:
        if tuple(previous) != (account, generation, command.expected + 1, command.enable):
            raise HTTPException(409, "操作编号已用于另一项索引选择")
    else:
        if choice(db, account, generation)["revision"] != command.expected:
            raise HTTPException(409, "索引已切换，请刷新后再操作")
        db.execute(
            "INSERT INTO asset_index_choice VALUES(?,?,?,?,?,unixepoch()+3600)",
            (str(command.commandId), account, generation, command.expected + 1, command.enable),
        )
    return choice(db, account, generation)


def words(text):
    return tuple(dict.fromkeys(normalize("NFKC", text).casefold().split()))


def matches(terms, *fields):
    value = normalize("NFKC", " ".join(str(x) for x in fields if x)).casefold()
    return all(term in value for term in terms)


def rows(db, asset_id):
    return db.execute(
        """SELECT e.version,e.body FROM evidence e WHERE e.asset=? AND NOT EXISTS
           (SELECT 1 FROM revoked_fragment r WHERE r.asset=e.asset AND r.version=e.version)
           ORDER BY e.version""", (asset_id,)
    ).fetchall()


def active(records, version):
    result = []
    replaced = set()
    for number, body in records:
        entry = json.loads(body)
        if entry["asset_version"] == version:
            replaced.add(entry.get("supersedes"))
            result.append({**entry, "version": number})
    return [item for item in result if item["version"] not in replaced]


def _grams(term, method):
    if method == TRIAL:
        yield from map(hash, term)
        return
    for i in range(len(term) - 1):
        yield hash(term[i:i + 2])


def _index(records, version, method):
    postings = {}
    for item in active(records, version):
        for token in words(item["kind"] + " · " + item["text"]):
            for gram in _grams(token, method):
                postings.setdefault(gram, set()).add(item["version"])
    return postings


def _stamp(records, version, method):
    if method != METHOD:
        return sha256(method.encode() + _stamp(records, version, METHOD)).digest()
    return sha256(json.dumps([version, [tuple(r) for r in records]], ensure_ascii=False).encode()).digest()


def version(db, asset, account=None, generation=None, *, rebuild=False):
    method = choice(db, account, generation)["method"]
    records = rows(db, asset["id"])
    stamp = _stamp(records, asset["version"], method)
    if rebuild:
        # Warm the same bounded index as ordinary searches. Large ledgers still
        # use the authoritative scan and must not claim a materialized index.
        with _lock:
            _indexes.pop(stamp, None)
        _candidates(records, asset["version"], ("标注",), method)
    with _lock:
        return {"method": method, "digest": stamp.hex(), "indexed": stamp in _indexes}


def _candidates(records, version, terms, method):
    grams = {gram for term in terms for gram in _grams(term, method)}
    if not records or not grams or sum(len(body) for _, body in records) > _MAX_CHARS:
        return None, "ledger"
    stamp = _stamp(records, version, method)
    with _lock:
        cached = _indexes.get(stamp)
        if cached is not None:
            _indexes.move_to_end(stamp)
    if cached is None:
        # Serve the rebuilding request from the ledger. A restart, correction or
        # withdrawal follows this same path, even when version numbers repeat.
        try:
            postings = _index(records, version, method)
            with _lock:
                _indexes[stamp] = postings, sum(map(len, postings.values()))
                size = sum(weight for _, weight in _indexes.values())
                while len(_indexes) > _MAX_ENTRIES or size > _MAX_POSTINGS:
                    _, (_, weight) = _indexes.popitem(last=False)
                    size -= weight
        except (MemoryError, RuntimeError):
            return None, "ledger"
        return None, "rebuilt"
    postings, _ = cached
    return set.intersection(*(postings.get(gram, set()) for gram in grams)), "index"


def lookup(db, asset, account, generation, terms, usage):
    """Caller supplies an admitted asset. Recheck live rights before any lookup."""
    from . import asset_knowledge, sku_library as sku

    key = asset["id"]
    current = sku.allow(db, key, usage or "research", account)
    access = asset_knowledge.access_version(db, current)
    records = rows(db, key)
    method = choice(db, account, generation)["method"]
    candidates, source = _candidates(records, current["version"], terms, method)
    ratings = asset_knowledge.assessments(db, key, account, generation)
    purposes = [
        {field: rating[field] for field in ("purpose", "usage", "decision", "revision", "fragment")}
        for rating in ratings if (not usage or rating["usage"] == usage)
        and matches(terms, rating["purpose"], rating["decision"])
    ]
    linked = {rating["fragment"] for rating in purposes if rating["fragment"] is not None}
    hits = []
    if candidates is None or candidates or linked:
        for item in active(records, current["version"]):
            number = item["version"]
            by_text = (candidates is None or number in candidates) and matches(terms, item["kind"], "·", item["text"])
            if by_text or number in linked:
                hits.append(item)
    versions = {item["version"] for item in hits}
    for rating in ratings:
        if rating["fragment"] in versions and (not usage or rating["usage"] == usage):
            summary = {field: rating[field] for field in ("purpose", "usage", "decision", "revision", "fragment")}
            if summary not in purposes:
                purposes.append(summary)
    return dict(method=method, source=source, assetVersion=current["version"],
                accessVersion=access, fragments=hits, purposes=purposes)
