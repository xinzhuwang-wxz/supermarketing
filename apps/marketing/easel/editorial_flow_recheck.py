"""Match corrections to original evidence, independently of card order or schedule overlap."""

from .editorial_archive_rules import _CORRECTIONS, _url
from .editorial_flow_runtime import digest


def source_keys(src):
    return {src.get("origin"), src.get("canonical"), src.get("url"), digest(src)} - {None, ""}


def correction_keys(sources):
    keys = set()
    for src in sources:
        if src.get("kind") not in _CORRECTIONS and not src.get("withdrawn") and not src.get("corrects"):
            continue
        keys.update(source_keys(src))
        target = src.get("corrects")
        if isinstance(target, str) and target:
            try:
                keys.add(_url(target))
            except ValueError:
                keys.add(target)  # A material ID can also identify the corrected source.
    return keys


def _facts(src):
    fields = ("text", "published", "withdrawn", "corrects", "visibility", "author", "locator")
    return digest([src.get(k) for k in fields])


class SourceChanges:
    """Bound retained conflicts by the waiting draft's own sources, regardless of overlap count."""

    def __init__(self, sources):
        self.known = {}
        self.corrections = set()
        self.changed = set()
        self.prior_changes = set()
        for src in sources:
            for key in source_keys(src):
                self.known.setdefault(key, set()).add(_facts(src))

    def observe(self, sources, *, later):
        self.corrections.update(correction_keys(sources) & self.known.keys())
        changed = self.changed if later else self.prior_changes
        for src in sources:
            for key in source_keys(src) & self.known.keys():
                if _facts(src) not in self.known[key]:
                    changed.add(key)

    def result(self, latest):
        if not latest and not self.corrections and not self.prior_changes:
            return None
        return dict(
            latest or dict(coverage=None, sources=[], checkedAt=None),
            correctionKeys=sorted(self.corrections),
            changedKeys=sorted(self.changed),
            priorChanges=sorted(self.prior_changes),
        )


class DeliveryCheck:
    """Read the latest scoped evidence while the delivery ledger is locked."""

    def __init__(self, rounds, inputs, refresh):
        self.held = {}
        self.evidence = {}
        self.corrections = set()
        self.changed = set()
        self.prior_changes = set()
        self.coverage = None
        self.updates = {}
        for prior in [*rounds.values(), inputs]:
            for gap in prior["gaps"]:
                # Older correction records identify affected manuscripts by targets alone.
                if not isinstance(gap, dict):
                    continue
                problem = gap.get("recheck", "correction")
                if problem not in {"correction", "changed"}:
                    continue
                for mid in gap.get("targets", []):
                    self.held[mid] = problem
                if gap.get("evidence"):
                    self.evidence[(gap["event"], gap["evidence"])] = problem
                if prior["checkedAt"] >= inputs["checkedAt"]:
                    self.corrections.update(gap.get("correctionKeys", []))
        if refresh:
            self.coverage = refresh["coverage"]
            self.changed.update(refresh.get("changedKeys", ()))
            self.prior_changes.update(refresh.get("priorChanges", ()))
            self.corrections.update(refresh.get("correctionKeys", ()))
            self.corrections.update(correction_keys(refresh["sources"]))
            for src in refresh["sources"]:
                for key in source_keys(src):
                    self.updates.setdefault(key, set()).add(_facts(src))

    def problem(self, story, versions, old):
        sources = story["sources"]
        if any(source_keys(src) & self.corrections for src in sources):
            return "correction"
        if old and old["manuscriptId"] in self.held:
            return self.held[old["manuscriptId"]]
        identity = story["event"], story["evidence"]
        if identity in self.evidence:
            return self.evidence[identity]
        if (old and old != versions[-1]) or (not old and versions != story["previous"]):
            return "superseded"
        # A genuine follow-up can supersede an older observation. Reuse cannot.
        conflicts = self.changed | self.prior_changes if old else self.changed
        if any(source_keys(src) & conflicts for src in sources):
            return "changed"
        if self.coverage is None:
            return None
        known = {}
        for src in sources:
            for key in source_keys(src):
                known.setdefault(key, set()).add(_facts(src))
        if any(self.updates.get(key, set()) - facts for key, facts in known.items()):
            return "changed"
        if any(self.coverage.get(src.get("sourceKey")) is not True for src in sources):
            return "coverage"
        return None
