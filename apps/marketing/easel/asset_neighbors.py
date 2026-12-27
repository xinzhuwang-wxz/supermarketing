"""Rebuild sparse vectors from current, pre-authorized annotations and ratings."""

from collections import defaultdict
from math import sqrt
import re
from unicodedata import normalize

METHOD = "annotation-purpose-cosine-v1"
# Bound per-query seed storage and per-fragment work. Candidates are streamed.
_MAX_TERMS = 256
_MAX_SEED_FRAGMENTS = 256
_MAX_RATINGS = 1024
_HAN = r"\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af"
_RUNS = re.compile(rf"([{_HAN}]+)|[^\W_{_HAN}]+")


def _terms(text):
    """Binary Chinese bigrams and whole words, without crossing punctuation."""
    terms = set()
    for match in _RUNS.finditer(normalize("NFKC", text[:4000]).casefold()):
        run = match.group()
        if match[1]:
            for i in range(len(run) - 1):
                terms.add(run[i : i + 2])
                if len(terms) >= _MAX_TERMS:
                    return terms
        elif len(run) >= 2 and not run.isdecimal():
            terms.add(run)
            if len(terms) >= _MAX_TERMS:
                break
    return terms


def _purposes(asset):
    # Each adopted purpose is a separate categorical dimension. Never tokenize
    # a reason, scope, or negative decision into evidence of similarity.
    accepted = defaultdict(set)
    blocked = defaultdict(set)
    ratings = asset.get("assessments", [])
    if len(ratings) > _MAX_RATINGS:
        return accepted, blocked  # A partial list could omit a restriction.
    for rating in ratings:
        if rating.get("state", "有效") != "有效":
            continue
        purpose = " ".join(normalize("NFKC", rating["purpose"]).casefold().split())
        if any(c.isalpha() for c in purpose):
            target = accepted if rating["decision"] == "采纳" else blocked
            target[rating.get("fragment")].add(purpose)
    return accepted, blocked


def _vectors(asset, fragment=None):
    accepted, blocked = _purposes(asset)
    whole = accepted[None] - blocked[None]
    if fragment is None and whole:
        yield None, set(), whole, whole
    for item in asset.get("fragments", []):
        number = item["version"]
        if fragment is not None and number != fragment:
            continue
        local = accepted.get(number, set()) - blocked[None] - blocked.get(number, set())
        purposes = (whole - blocked.get(number, set())) | local
        terms = _terms(item["text"])
        if terms or local or fragment is not None:
            yield number, terms, purposes, local


def _order(hit):
    return (-hit["score"], not hit["sharedPurpose"], hit["id"], hit["fragment"] or 0)


def rank(
    seed: dict, candidates: list[dict], *, fragment: int | None = None, explain: bool = False
) -> list[dict]:
    """Best matching pair per asset. Relevance does not imply clearance for use."""
    if fragment is None and len(seed.get("fragments", [])) > _MAX_SEED_FRAGMENTS:
        # Use the newest seed annotations, irrespective of input order.
        from heapq import nlargest

        seed = dict(
            seed,
            fragments=nlargest(
                _MAX_SEED_FRAGMENTS, seed["fragments"], key=lambda row: row["version"]
            ),
        )
    sources = list(_vectors(seed, fragment))
    if not sources:
        return []

    best = {}
    for asset in candidates:
        key = asset["id"]
        if key == seed["id"]:
            continue
        for number, terms, purposes, local in _vectors(asset):
            for source, origin, uses, _ in sources:
                common = len(terms & origin)
                shared = not uses.isdisjoint(purposes)
                # An inherited purpose alone identifies only the whole asset.
                if not common and uses.isdisjoint(local):
                    continue
                cosine = common / sqrt(len(terms) * len(origin)) if common else 0.0
                # Suppress weak incidental overlap. Exact purpose alone is
                # weaker than a strong text match; both together can reach 1.
                if not shared and cosine < 0.2:
                    continue
                hit = dict(
                    id=key,
                    score=round(0.7 * cosine + 0.3 * shared, 6),
                    fragment=number,
                    sharedPurpose=shared,
                )
                if explain:
                    hit["sourceFragment"] = source
                if key not in best or _order(hit) < _order(best[key]):
                    best[key] = hit
    return sorted(best.values(), key=_order)
