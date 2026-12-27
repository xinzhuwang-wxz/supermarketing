"""Exact creative review boundaries. Channel authorization remains an independent decision."""

from hashlib import sha256
import json

from fastapi import HTTPException

from . import asset_knowledge, shared_objects, sku_library


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def files(db, version):
    return [tuple(row) for row in db.execute(
        "SELECT key,name,mime,digest FROM creative_file WHERE version=? ORDER BY rowid", (version,)
    )]


def asset_permissions(store, account, body, context, *, verify=False):
    """Recheck only the references pinned by this creative, never the whole catalog."""
    material = body.get("materials", {})
    sources = [material, *(material.get("footage") or [])]
    sources.extend(material.get(key) or {} for key in ("detailPhoto", "replacementCover", "interview"))
    ids = {item["assetId"] for item in sources if item.get("assetId")}
    ids.update(ref["key"] for ref in (context or {}).get("references", [])
               if ref["kind"] in ("asset", "fragment", "style"))
    versions = {}
    if ids:
        with sku_library.connect(store.directory.root) as db:
            for source in ids:
                sku_library.permitted(db, source, account)
                asset = sku_library.current(db, source)
                versions[source] = asset_knowledge.access_version(db, asset)
                if not verify:
                    continue
                for item in sources:
                    if item.get("assetId") != source:
                        continue
                    if item.get("assetVersion", asset["version"]) != asset["version"] or (
                        item.get("sourceSha256") or item.get("sha256") or asset["digest"]
                    ) != asset["digest"]:
                        raise HTTPException(409, "本版原素材或片段版本已变化，请重新组版")
                shared_objects.load_blob(db, "blob", asset["digest"])
    return digest(versions)


def snapshot(store, db, row, body, context):
    """Lock the rendered combination, editorial proof and target independently of later reviews."""
    vid, account = row["id"], row["account"]
    evidence = db.execute("SELECT body FROM creative_generation_review WHERE version=?", (vid,)).fetchone()
    manifest = files(db, vid)
    scope = {
        "stage": "delivery", "accountId": account, "workId": row["work"], "versionId": vid,
        "contentDigest": digest([row["body"], manifest]),
        "filesDigest": digest(manifest), "fileCount": len(manifest),
        "checksDigest": digest(evidence[0] if evidence else None),
        "permissionDigest": asset_permissions(store, account, body, context, verify=True),
    }
    if row["run"] or body.get("sourceRun"):
        target = store.directory.get(account)
        scope.update(platform=target["platform"], bindingGeneration=target["bindingGeneration"])
    return scope


def is_delivery(review):
    # Whole-creative approvals written before staged review retain their historical meaning.
    return (review.get("stage", "delivery") == "delivery" and review.get("part") == "whole"
            and review.get("decision") == "approve")


def validate_scope(recorded, current, archived):
    if recorded is None:
        return
    keys = ("accountId", "workId", "versionId", "contentDigest", "filesDigest", "fileCount", "checksDigest")
    if any(recorded.get(k) != current[k] for k in keys):
        raise HTTPException(409, "所用成品、文件顺序或审校依据与批准时不一致，请重新审阅")
    if not archived and recorded != current:
        raise HTTPException(409, "目标账号、绑定或素材权限已变化，请重新审阅")


def match_manifest(manifest, package):
    """Old handoffs are byte-pinned even when they predate a persisted approval digest."""
    fields = ("key", "name", "mime", "sha256")
    if ([tuple(item.get(k) for k in fields) for item in manifest["files"]] !=
            [tuple(item.get(k) for k in fields) for item in package["files"]]):
        raise HTTPException(409, "成品文件或顺序与原交付清单不一致，请重新准备")
    if manifest.get("approvalScope") != package.get("approvalScope") or (
        manifest.get("approvalScopeId") != package.get("approvalScopeId")
    ):
        raise HTTPException(409, "原交付对应的批准范围已变化，请重新准备")
