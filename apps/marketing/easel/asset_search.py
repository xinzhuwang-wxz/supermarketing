"""Local annotation search. The cache holds candidate IDs, never grants or text."""

from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock
from unicodedata import normalize

METHOD = "annotation-bigram-v1"
# Bounded, process-local. Different workspaces and restored snapshots are keyed
# by their actual evidence, not a timestamp or a row count.
_indexes = OrderedDict()
_lock = Lock()
_MAX_CHARS = 32768
_MAX_ENTRIES = 1024
_MAX_POSTINGS = 65536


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


def _grams(term):
    for i in range(len(term) - 1):
        yield hash(term[i:i + 2])


def _index(records, version):
    postings = {}
    for item in active(records, version):
        for token in words(item["kind"] + " · " + item["text"]):
            for gram in _grams(token):
                postings.setdefault(gram, set()).add(item["version"])
    return postings


def _candidates(records, version, terms):
    grams = {gram for term in terms for gram in _grams(term)}
    if not records or not grams or sum(len(body) for _, body in records) > _MAX_CHARS:
        return None, "ledger"
    stamp = sha256(json.dumps([version, [tuple(r) for r in records]], ensure_ascii=False).encode()).digest()
    with _lock:
        cached = _indexes.get(stamp)
        if cached is not None:
            _indexes.move_to_end(stamp)
    if cached is None:
        # Serve the rebuilding request from the ledger. A restart, correction or
        # withdrawal follows this same path, even when version numbers repeat.
        try:
            postings = _index(records, version)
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
    candidates, source = _candidates(records, current["version"], terms)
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
    return dict(method=METHOD, source=source, assetVersion=current["version"],
                accessVersion=access, fragments=hits, purposes=purposes)
