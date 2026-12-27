"""Read-only reconstruction of used media, delivered bytes and exact feedback inputs."""

from contextlib import closing
import json
import sqlite3

from fastapi import HTTPException

from . import asset_knowledge, asset_search, shared_objects, sku_library


def material_uses(body, files):
    """Context references are candidates. Only map an output backed by a render input."""
    materials = body.get("materials", {})
    photo = materials.get("photograph") or {}
    positions = body.get("cardPositions", {})
    result = []

    def add(key, role, source, *, fragment=None, seconds=None, region=None, movie=None):
        if key not in files:
            return
        keys = [key]
        if key in ("photo", "detail"):
            # The renderer alternates photos by paragraph, not by card page.
            keys.extend(card for card, paragraph in positions.items() if card in files and (
                "detail" if "detail" in files and paragraph % 2 == 0 else "photo"
            ) == key)
        source = source or {}
        result.append(dict(key=key, role=role, assetId=source.get("assetId"), assetVersion=source.get("assetVersion"),
                           sourceSha256=source.get("sourceSha256") or source.get("sha256"),
                           fragment=fragment, seconds=seconds, region=region, outputs=keys, movie=movie,
                           paragraphs={card: positions[card] for card in keys if card in positions}))

    add("photo", "正文主图", materials)
    if materials.get("detailPhoto"):
        add("detail", "补充图片", materials["detailPhoto"])
    else:
        add("detail", "主图局部", materials, fragment=photo.get("cropFragment"), region=photo.get("crop"))
    if materials.get("replacementCover"):
        add("cover", "替换封面", materials["replacementCover"])
    elif "cover" in files and files["cover"]["sha256"] in (
        materials.get("sourceSha256"), body.get("mediaRecipe", {}).get("sha256")
    ):
        add("cover", "封面", materials)
    else:
        add("cover", "封面", None)
    interview = materials.get("interview") or {}
    for index, clip in enumerate(interview.get("fragments", []), 1):
        add(f"audio-{index}", "访谈节选", interview, fragment=clip["version"], seconds=clip["seconds"])
    for index, clip in enumerate(materials.get("footage", []), 1):
        actual = clip.get("actual", {})
        add(f"video-{index}", "视频镜头", clip, fragment=clip["fragment"], seconds=clip["seconds"],
            region=actual.get("region"), movie=actual)
    return result


def source_status(db, account, generation, entry, checked):
    basic = {k: entry[k] for k in ("key", "role", "outputs")}
    aid = entry["assetId"]
    if not aid or not entry["assetVersion"] or not entry["sourceSha256"]:
        return dict(basic, state="unknown")
    if not db:
        return dict(basic, state="missing")
    try:
        asset = sku_library.allow(db, aid, "research", account)
        if asset["version"] != entry["assetVersion"] or asset["digest"] != entry["sourceSha256"]:
            return dict(basic, state="changed", assetVersion=entry["assetVersion"])
        if aid not in checked:
            shared_objects.load_blob(db, "blob", asset["digest"])
            checked.add(aid)
        entry = dict(entry)
        if entry["fragment"]:
            # The active-only search index intentionally drops corrected marks.
            # Read the authorized history only after checking the entire original.
            history = {number: json.loads(body) for number, body in asset_search.rows(db, aid)}
            mark = history.get(entry["fragment"])
            if not mark or mark["asset_version"] != asset["version"]:
                return dict(basic, state="changed", assetVersion=entry["assetVersion"])
            fields = ("kind", "text", "method", "confidence", "certainty", "source", "coverage", "seconds", "region", "supersedes")
            entry["annotation"] = {k: mark.get(k) for k in fields}
            latest = entry["fragment"]
            for number, item in history.items():
                if item["asset_version"] == asset["version"] and item.get("supersedes") == latest:
                    latest = number
            if latest != entry["fragment"]:
                entry["correction"] = dict(version=latest, **{k: history[latest].get(k) for k in fields})
        ratings = asset_knowledge.assessments(db, aid, account, generation, history=True)
        def decisions(usage):
            return [
                {key: r.get(key) for key in ("purpose", "revision", "decision", "reason", "state", "scope")}
                for r in ratings if r["fragment"] == entry["fragment"]
                and r["usage"] == usage and r["state"] != "历史"
            ]

        if "correction" not in entry:
            entry["accessVersion"] = asset_knowledge.access_version(db, asset)
        return dict(entry, state="changed" if "correction" in entry else "available", name=asset["name"],
                    assessments=decisions("research"), productionAssessments=decisions("production"))
    except HTTPException as exc:
        return dict(basic, state="restricted" if exc.status_code == 403 else "missing")
    except sqlite3.OperationalError:
        return dict(basic, state="unavailable")


def delivery_history(db, row, files):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "manual_delivery" not in tables:
        return []
    from .feedback_observations import rehearsal_deliveries

    account, work, version = row["account"], row["work"], row["id"]
    simulations = rehearsal_deliveries(db, account)
    result = []
    publications = {}
    for d in db.execute("""SELECT * FROM manual_delivery
            WHERE account=? AND work=? AND version=? ORDER BY rowid DESC""", (account, work, version)):
        manifest = json.loads(d["manifest"])
        keys = {item["key"]: item["sha256"] for item in manifest.get("files", [])}
        aligned = (keys == {k: f["sha256"] for k, f in files.items()} and bool(keys)
                   and all(manifest.get(k) == value for k, value in (
                       ("workId", work), ("accountId", account), ("versionId", version),
                       ("reviewId", d["review"]), ("bindingGeneration", d["generation"]), ("deliveryId", d["id"]))))
        actions = {r[0] for r in db.execute("SELECT action FROM manual_delivery_event WHERE delivery=?", (d["id"],))}
        item = dict(deliveryId=d["id"], reviewId=d["review"], platform=d["platform"], generation=d["generation"],
                    created=manifest["createdAt"], digest=d["digest"], aligned=aligned,
                    state="declared" if "confirm" in actions else "handed" if "handoff" in actions else "prepared",
                    simulation=d["id"] in simulations, publications=[])
        result.append(item)
        if not aligned or "feedback_publication" not in tables:
            continue
        for record in db.execute("""SELECT id,body FROM feedback_publication
                WHERE account=? AND delivery=? ORDER BY rowid DESC""", (account, d["id"])):
            pub = json.loads(record["body"])
            if item["simulation"] and pub.get("source") != "simulation":
                item["sourceConflict"] = True
                continue
            if not all(pub.get(key) == manifest.get(key) for key in (
                "accountId", "workId", "versionId", "deliveryId", "reviewId", "bindingGeneration"
            )) or pub["publicationId"] != record["id"]:
                continue
            same = (pub.get("sameAsDelivered") and pub.get("actualTitle") == manifest.get("title")
                    and pub.get("actualBodySha256") == keys.get("body") and bool(keys.get("body")))
            changed = not pub.get("sameAsDelivered") and bool(pub.get("actualText"))
            snapshot = dict(publicationId=record["id"], source=pub["source"], observedAt=pub["observedAt"],
                            title=pub.get("actualTitle"), textState="same" if same else "edited" if changed else "unknown",
                            bodySha256=pub.get("actualBodySha256"), windows=[])
            item["publications"].append(snapshot)
            publications[record["id"]] = (pub, snapshot)
    if publications and {"feedback_report", "feedback_observation"} <= tables:
        add_windows(db, account, version, publications)
    return result


def add_windows(db, account, version, publications):
    from .feedback_observations import Feedback, checksum, observation_basis, report_basis

    query = """SELECT r.body AS report, o.body AS observation, i.value AS input
        FROM feedback_report r JOIN json_each(r.body,'$.inputManifest.inputs') i
        LEFT JOIN feedback_observation o ON o.account=r.account AND o.id=json_extract(i.value,'$.observationId')
        WHERE r.account=? AND json_extract(i.value,'$.versionId')=? ORDER BY r.rowid DESC"""
    sources = None
    for row in db.execute(query, (account, version)):
        ref = json.loads(row["input"])
        if ref.get("publicationId") not in publications:
            continue
        pub, snapshot = publications[ref["publicationId"]]
        report = json.loads(row["report"])
        manifest = report["inputManifest"]
        observation = json.loads(row["observation"]) if row["observation"] else {}
        if (manifest["scope"] != "work" or manifest["accountId"] != account or
                checksum(manifest) != report["inputManifestSha256"] or checksum(observation) != ref["sha256"]
                or checksum(pub) != ref.get("publicationSha256") or
                not all(observation.get(k) == pub.get(k) for k in ("publicationId", "accountId", "workId", "versionId", "deliveryId"))):
            snapshot["incomplete"] = True
            continue
        if "observationBasis" not in manifest and sources is None:
            sources = dict(db.execute("SELECT id,json_extract(body,'$.source') FROM feedback_publication WHERE account=?", (account,)))
        definition = manifest["definition"]
        # A report may aggregate multiple works. Show this observation, never the report total.
        value = Feedback.calculate(definition, [observation])
        snapshot["windows"].append(dict(
            reportId=report["reportId"], reportVersion=report["version"], reportInputs=len(manifest["inputs"]),
            reportBasis=report_basis(manifest, sources), basis=observation_basis(observation["source"], pub["source"]),
            metric=definition["name"], unit=definition["unit"], denominatorLabel=definition["denominator"],
            start=manifest["windowStart"], end=manifest["windowEnd"], observationId=ref["observationId"],
            revision=ref["revision"], source=observation["source"], value=value["value"],
            numerator=observation["value"], denominator=value["denominator"],
        ))


def inspect(store, account, vid):
    path = store.directory.root / "signals.sqlite3"
    if not path.is_file():
        raise HTTPException(404, "作品台账不存在")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        row = store.row(db, vid)
        if row["account"] != account:
            raise HTTPException(403, "此作品属于另一经营账号")
        body = json.loads(row["body"])
        files = {r["key"]: dict(key=r["key"], name=r["name"], sha256=r["digest"]) for r in db.execute(
            "SELECT key,name,digest FROM creative_file WHERE version=? ORDER BY rowid", (vid,)
        )}
        deliveries = delivery_history(db, row, files)
        sources = material_uses(body, files)
    generation = store.directory.get(account)["bindingGeneration"]
    checked = set()
    library = store.directory.root / "sku-library.sqlite3"
    if library.is_file() and sources:
        with closing(sqlite3.connect(library.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as assets:
            assets.row_factory = sqlite3.Row
            assets.execute("BEGIN")
            selection = None
            if assets.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='node_selection'").fetchone():
                selection = assets.execute("SELECT metadata FROM node_selection WHERE manifest=?",
                                           (body.get("sourceRun", {}).get("manifestId"),)).fetchone()
            recorded = json.loads(selection[0]).get("bindingGeneration", 0) if selection else 0
            if recorded == generation:
                uses = [source_status(assets, account, generation, entry, checked) for entry in sources]
            else:
                uses = [dict(key=e["key"], role=e["role"], outputs=e["outputs"], state="restricted")
                        for e in sources]
    else:
        uses = [source_status(None, account, generation, entry, checked) for entry in sources]
    return dict(accountId=account, workId=row["work"], versionId=vid, number=row["number"],
                packageVersion=body.get("sourceRun", {}).get("packageVersion"), bindingGeneration=generation,
                files=files, uses=uses, deliveries=deliveries)
