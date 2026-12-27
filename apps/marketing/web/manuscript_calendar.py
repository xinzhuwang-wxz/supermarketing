"""Project one calendar entry per manuscript until its publication workflow has an entry."""

from datetime import datetime
import re
from zoneinfo import ZoneInfo

from easel.manual_publish import PLATFORMS
from easel.manuscript_channels import CHANNEL_FORMATS
from web.manuscript_extensions import source_issues

STUDIO_SOURCE = "manuscript-studio"
CALENDAR_RECEIPT = "calendar-manual"


def current_versions(item: dict) -> list[dict]:
    return [
        version for version in item["variants"]
        if not version.get("requestOnly")
        and (
            version["platform"] == "wechat-oa"
            or version["format"] not in {"script", "video"}
            or version["format"] in CHANNEL_FORMATS.get(version["platform"], ())
        )
    ]


def studio_variant(item: dict) -> dict:
    versions = current_versions(item)
    for version in reversed(versions):
        if version["platform"] == "wechat-oa" and version["format"] == "article":
            return version
    return versions[-1] if versions else {}


def calendar_versions(item: dict) -> list[dict]:
    return [
        {
            "id": version["id"],
            "title": version["title"] or item["title"] or "未命名稿件",
            "platform": PLATFORMS.get(version["platform"], ("", ""))[0],
            "accountId": version.get("accountId", ""),
            "revision": version["revision"],
            "reviewed": bool(version.get("reviewedAt")),
            "status": "published" if version["status"] == "published" else "draft",
            "date": version.get("date") or "",
            "url": version.get("url", "") if version["status"] == "published" else "",
            "editable": version["status"] != "published" or version.get("receiptSource") == CALENDAR_RECEIPT,
        }
        for version in current_versions(item)
    ]


def review_fields(item: dict, variant: dict) -> dict:
    raw_publication = item.get("manualPublication") and variant.get("status") != "published"
    return {
        "manuscriptId": item["id"],
        "manuscriptVariantId": variant.get("id", ""),
        "manuscriptPublicationVariantId": "" if raw_publication else variant.get("id", ""),
        "manuscriptRevision": None if raw_publication else variant.get("revision"),
        "manuscriptReviewPassed": bool(variant.get("reviewedAt")),
    }


def studio_row(item: dict, variant: dict | None = None) -> dict:
    row_id = f"manuscript-{item['id']}"
    if variant is not None:
        row_id += f"-{variant['id']}"
    else:
        variant = studio_variant(item)
    published = variant.get("status") == "published"
    recorded = item.get("manualPublication") or {}
    platform = variant.get("platform") or item.get("metadata", {}).get("platform")
    day = datetime.fromisoformat(item["createdAt"]).astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
    return {
        "id": row_id,
        **review_fields(item, variant),
        "kind": "content",
        "source": STUDIO_SOURCE,
        "title": variant.get("title") or item["title"] or "未命名稿件",
        "platform": PLATFORMS.get(platform, ("", ""))[0] if isinstance(platform, str) else "",
        "accountId": variant.get("accountId", ""),
        "date": (variant.get("date") if published else recorded.get("date")) or day,
        "time": "",
        "note": "",
        "url": variant.get("url", "") if published else "",
        "status": "published" if published or recorded else "draft",
        "manuscriptStatusEditable": not published or variant.get("receiptSource") == CALENDAR_RECEIPT,
        "manuscriptVersions": [] if recorded and not published else calendar_versions(item),
    }


def with_studio_rows(rows: list[dict], items: list[dict], read_operation) -> list[dict]:
    row_ids = {row.get("id") for row in rows}
    represented = set()
    linked_drafts = set()
    receipts = {}
    linked_variants = {}
    receipt_fields = {}
    version_options = {}
    published_variants = set()
    for item in items:
        key = item["id"]
        version_options[key] = calendar_versions(item)
        for variant in item["variants"]:
            linked_variants[variant["id"]] = (item, variant)
            if variant.get("status") == "published":
                published_variants.add(variant["id"])
                if variant.get("receiptId") in row_ids:
                    represented.add(key)
                    receipts[variant["id"]] = variant["receiptId"]
                    receipt_fields[variant["receiptId"]] = review_fields(item, variant)
            if variant.get("scheduleId"):
                linked_drafts.add(variant["scheduleId"])
    ordinary = []
    for row in rows:
        if row.get("manuscriptId") and row.get("manuscriptVariantId"):
            receipt = receipts.get(row["manuscriptVariantId"])
            if row["manuscriptVariantId"] in published_variants and row.get("id") != receipt:
                continue
            if row.get("status") == "draft" and row.get("id") not in linked_drafts:
                continue
            represented.add(row["manuscriptId"])
        if row.get("source") == "publish-page" and row.get("status") == "draft" and row.get("operation_id"):
            # A WeChat draft receipt belongs to its studio version.
            try:
                operation = read_operation(row["operation_id"])
            except (OSError, ValueError, KeyError, TypeError):
                operation = {}
            linked = re.match(r"manuscript-draft-([a-f0-9]{32})-", operation.get("idempotency_key") or "")
            if linked and linked[1] in linked_variants and (operation.get("payload") or {}).get("draft") is True:
                continue
        if fields := receipt_fields.get(row.get("id")):
            row = dict(row, **fields, manuscriptStatusEditable=False,
                       manuscriptVersions=version_options[fields["manuscriptId"]])
        elif linked := linked_variants.get(row.get("manuscriptVariantId")):
            row = dict(row, **review_fields(*linked), manuscriptStatusEditable=True,
                       manuscriptVersions=version_options[linked[0]["id"]])
        ordinary.append(row)
    drafts = [item for item in items if item["id"] not in represented]
    issues = source_issues(drafts)
    for item in items:
        key = item["id"]
        confirmations = [variant for variant in item["variants"]
                         if variant["status"] == "published" and variant.get("receiptId") not in row_ids]
        if confirmations:
            ordinary.extend(studio_row(item, variant) for variant in confirmations)
            continue
        if key in represented:
            continue
        entry = studio_row(item)
        if key in issues and entry["status"] == "draft":
            entry["sourceBlock"] = issues[key][1]
        ordinary.append(entry)
    return ordinary
