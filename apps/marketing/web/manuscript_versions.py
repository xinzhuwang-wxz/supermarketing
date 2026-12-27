"""Read-only, account-scoped editorial milestones and verified historical images."""
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException, Request, Response

from easel import wechat_browser_readback as readback
from easel.manuscripts import Conflict, Missing
from easel.output_library import library_file
from web.manuscript_generation import visible
from web.manuscript_extensions import missing_cover, require_source
from web.output_access import require_export_media, variant_generation
from web.wechat_readback import named_read_fingerprint


_PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
_MANUAL = {"manual-unverified", "manual-note", "calendar-manual"}
_IMAGE = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp", ".gif": "gif", ".avif": "avif"}


def _rows(api, store, key, vid, revision, request):
    item = store.get(key)
    live = next((v for v in item["variants"] if v["id"] == vid), None)
    if not live:
        raise Missing("找不到该平台稿")
    scope = api._scope(item, live, request)
    require_source(item)
    for entry in (item, live):
        if not visible(api.web.OPERATING_ACCOUNTS, entry.get("generationContract") or {}, request):
            raise HTTPException(403, "请核对原稿与当前稿件的账号和绑定")
    if live.get("accountId") and variant_generation(live) != scope["generation"]:
        raise Conflict("无法核对稿件的账号绑定")
    if live["revision"] != revision:
        raise Conflict("稿件已更新，请刷新后查看")
    history = item.get("variantEdits", {}).get(vid)
    if history and (history.get("originalId"), history.get("variantId")) != (key, vid):
        raise Conflict("无法核对修订记录的归属")
    snapshots = (history or {}).get("snapshots", {})
    facts = (history or {}).get("versionFacts", {})
    rows = {}
    for number, row in snapshots.items():
        if (row.get("id") != vid or row.get("createdAt") != live["createdAt"]
                or str(row.get("revision")) != number or not 0 < row["revision"] < revision
                or row.get("requestOnly") or row.get("platform") != live["platform"]
                or row.get("accountId") != live["accountId"]
                or row.get("creationAccountId", "") != live.get("creationAccountId", "")):
            continue
        receipt = facts.get(number, {})
        generation = variant_generation(row)
        pinned = receipt.get("bindingGeneration", generation)
        if live["accountId"]:
            if (pinned != scope["generation"] or type(pinned) is not int
                    or generation is not None and generation != pinned):
                continue
        if row.get("ownerEpoch", 0) != scope["ownerEpoch"]:
            # Selecting this same author's first destination advances the epoch.
            if not (live.get("creationAccountId") and not row.get("publishTargetChosen")
                    and live.get("publishTargetChosen") and row.get("ownerEpoch", 0) + 1 == scope["ownerEpoch"]):
                continue
        rows[row["revision"]] = dict(row, date=receipt.get("date"), receiptSource=receipt.get("receiptSource"))
    if live.get("scheduleId"):
        schedule = next((s for s in api.web._read_schedule() if s.get("id") == live["scheduleId"]), None)
        live = api._calendar_view(live, schedule)
    rows[revision] = live
    # A source is a separate immutable document, never a reconstructed first revision.
    first = rows.get(1, {})
    if not first or any(item.get(k) != first.get(k) for k in ("title", "body", "mediaHashes")):
        rows[0] = dict(title=item["title"], body=item["body"], media=item["media"],
                       mediaHashes=item["mediaHashes"], status="source", updatedAt=item["createdAt"],
                       platform=live["platform"], format=live["format"])
    return item, rows, scope


def _delivery(api, item, row, request):
    """Use the exact content intent and local cached observation. Never refresh the channel."""
    account = row.get("accountId")
    generation = row.get("publishTargetGeneration")
    if (row["platform"] != "wechat-oa" or row["format"] != "article" or not account
            or not row.get("publishTargetChosen") or not generation or row.get("manualOnly")):
        return {}
    web = api.web
    try:
        web._require_restored_outputs()
        web._require_publication_actor(account, request)
        fingerprint = named_read_fingerprint(web, account, generation)
        _, record, *_ = api._wechat_intent(item, row, fingerprint)
        if not record:
            return {}
        web._authorize_publication(record, request)
        if not api._draft_id(record):
            return {"delivery": "accepted" if record["state"] == "remote_succeeded" else "unknown"}
        store = web._publish_store()
        target = readback.target(store, record["operation_id"])
        if (target.account, target.original_generation, target.fingerprint) != (account, generation, fingerprint):
            return {}
        seen = readback.cached(store, target, generation)
        if named_read_fingerprint(web, account, generation) != fingerprint:
            return {}
        result = {"delivery": "saved", "savedAt": seen["originalAt"]}
        if seen["status"] in {"published", "deleted", "sent"}:
            result.update(delivery=seen["status"], publishedAt=seen.get("publishedAt") or seen.get("sentAt"),
                          titleMatched=seen.get("titleMatched"))
        return result
    except (HTTPException, *readback.INVALID):
        return {"delivery": "unknown"}


def _project(api, item, rows, request):
    result = []
    latest = max(rows)
    for number, row in sorted(rows.items()):
        stamp = row.get("reviewedAt")
        final = row["status"] == "reviewed" and stamp and stamp == row.get("updatedAt")
        registered = row["status"] == "published"
        if number not in (0, 1, latest) and not final and not registered:
            continue
        kind = {0: "original", 1: "initial"}.get(number, "saved")
        if final:
            kind = "confirmed"
        if registered:
            kind = "manual" if row.get("receiptSource") in _MANUAL else "unknown"
        images = []
        article = number > 0 and row["platform"] == "wechat-oa" and row["format"] == "article"
        for i, path in enumerate(row.get("media", [])):
            images.append(dict(cover=article and not i and not missing_cover(item, row),
                               after=(row.get("placements") or {}).get(path),
                               caption=(row.get("captions") or {}).get(path, "")))
        result.append(dict(revision=number, kind=kind, at=row.get("updatedAt"), title=row["title"],
                           body=row["body"], summary=row.get("summary") or "", images=images,
                           day=row.get("date") if registered else None,
                           **(_delivery(api, item, row, request) if final or registered else {})))
    return result[::-1]


def register(router, api, base):
    @router.get(base + "/versions")
    def versions(key: str, vid: str, revision: int, request: Request, response: Response):
        response.headers.update(_PRIVATE)
        with api._store() as store:
            item, rows, _ = _rows(api, store, key, vid, revision, request)
        return _project(api, item, rows, request)

    @router.get(base + "/versions/{number}/images/{index}")
    def image(key: str, vid: str, revision: int, number: int, index: int, request: Request):
        with api._store() as store:
            _, rows, scope = _rows(api, store, key, vid, revision, request)
        row = rows.get(number, {})
        try:
            if 0 <= index < len(row.get("media", [])):
                name = row["media"][index]
                mime = _IMAGE[Path(name).suffix.lower()]
                require_export_media(api.web, request, [name], package_account=scope["accountId"])
                path = library_file(api.web.OUTPUTS_DIR, name, allow_root_media=True)
                data = path.read_bytes()
                if sha256(data).hexdigest() == row["mediaHashes"][index]:
                    return Response(data, media_type="image/" + mime, headers=_PRIVATE)
        except (KeyError, IndexError, OSError, ValueError, HTTPException):
            pass
        raise HTTPException(404, "原图已变化或暂不可查看", headers=_PRIVATE)
