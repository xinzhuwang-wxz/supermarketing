"""Read models for a shared manuscript store without a dependency on a web server."""

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
from types import MappingProxyType



@dataclass(frozen=True)
class ManuscriptSource:
    read_records: Callable[[], dict | None]
    source_issue: Callable[[dict, dict | None], tuple[int, str] | None]
    missing_cover: Callable[[dict, dict], bool]


SOURCES = MappingProxyType({})


def source_issues(items: list[dict]) -> dict[str, tuple[int, str]]:
    """Check each source against one snapshot across the selected drafts."""
    records = {}
    issues = {}
    for item in items:
        name = item["source"]
        source = SOURCES.get(name)
        if source is None:
            continue
        if name not in records:
            records[name] = source.read_records()
        issue = source.source_issue(item, records[name])
        if issue:
            issues[item["id"]] = issue
    return issues


def missing_cover(item: dict, fields: dict) -> bool:
    if fields.get("coverMissing"):
        return True
    source = SOURCES.get(item["source"])
    return source is not None and source.missing_cover(item, fields)


def ops_owner(item):
    meta = item.get("metadata") if item.get("source") == "ops" else None
    return meta if meta and meta.get("accountId") else {}


def original_scope(item):
    """A private original owns every derivative, including versions with no publishing target."""
    for record in (item.get("creationReceipt"), item.get("generationContract"), item.get("metadata")):
        if isinstance(record, dict) and record.get("accountId"):
            return record
    return {}


def calendar_view(variant: dict, row: dict | None) -> dict:
    """Project external calendar changes without modifying stored content or approving a publication."""
    if not variant["scheduleId"] or variant["status"] == "published":
        return variant
    attached = (
        row
        and row.get("manualDraftKey") == variant["scheduleRevision"]
        and row.get("manuscriptVariantId") == variant["id"]
    )
    if attached and row.get("status") == "published":
        return dict(
            variant, status="published", date=row["date"], time=row.get("time", ""),
            url=row.get("url", ""), receiptSource="calendar-manual",
        )
    attached = attached and row.get("status") == "scheduled"
    if attached and (row.get("date"), row.get("time")) == (
        variant["date"],
        variant["time"],
    ):
        return variant
    stamp = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    if attached:
        return dict(
            variant, date=row["date"], time=row.get("time", ""), calendarStamp=stamp
        )
    return dict(
        variant,
        scheduleId="",
        scheduleRevision="",
        date="",
        time="",
        calendarStamp=stamp,
        status="handed_off" if variant["packagePath"] else "reviewed",
    )
