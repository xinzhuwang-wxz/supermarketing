"""Explicit, version-pinned commercial assertions in a rendered creative."""

from contextlib import closing
import json
import sqlite3

from fastapi import HTTPException

from . import account_catalog, sku_library
from .account_packages import AccountPackages


def available(directory, account, run_package, sku, variant):
    """Offer the originally pinned package and a deliberate update from the active package."""
    packages = AccountPackages(directory)
    with packages.db() as db:
        head = packages.head(db, account)
        result = []
        for number in dict.fromkeys((run_package, head["active"])):
            fields = packages.version(db, account, number)["fields"]
            if not fields.get("product"):
                continue
            product = json.loads(fields["product"])
            if not product.get("catalogVersion"):
                continue
            data = account_catalog.catalog(db, directory.root, product["productId"])
            snapshot = next((v for v in data["history"] if v["version"] == product["catalogVersion"]), None)
            if not snapshot:
                continue
            item = next((v for v in snapshot["variants"] if (v["sku"], v["variant"]) == (sku, variant)), None)
            if not item or not item.get("fact"):
                continue
            observations = [o for o in data["observations"] if o["id"] in snapshot["observationIds"]
                            and o["variantId"] == item["variantId"]]
            if observations:
                result.append(dict(productId=product["productId"], name=data["name"], sku=sku, variant=variant,
                                   variantId=item["variantId"], factVersion=item["version"],
                                   activePackage=number == head["active"], runPackage=number == run_package,
                                   catalogVersion=snapshot["version"], packageVersion=number,
                                   catalogActor=snapshot["actor"], catalogCreated=snapshot["created"],
                                   observations=observations))
        return result


def options(store, db, account, work, run_id):
    row = store.runs.run(db, account, work, run_id)
    if row["state"] != "completed":
        raise HTTPException(409, "请先完成工作执行")
    with sku_library.connect(store.directory.root) as db:
        asset = sku_library.allow(db, row["asset"], "production", account)
    return available(store.directory, account, row["package"], asset["sku"], asset["variant"])


def sentence(item):
    amount = "售价 " + item["value"] + " " + item["currency"] if item["kind"] == "price" else "可售库存 " + item["value"] + " 件"
    return item["channel"] + " · " + amount


def replace(directory, account, body, package_version, observation_ids):
    previous = body.pop("catalogClaims", None)
    paragraphs = body["paragraphs"]
    if previous:
        if len(paragraphs) != previous["index"] + 1 or paragraphs[-1] != previous["text"]:
            raise HTTPException(409, "原目录引用段落不一致，请重新组版")
        paragraphs.pop()
    if not observation_ids:
        if not previous:
            raise HTTPException(422, "请选择要引用的观察")
        return
    materials = body["materials"]
    choices = available(directory, account, body["sourceRun"]["packageVersion"], materials["sku"], materials["variant"])
    selected = next((scope for scope in choices if scope["packageVersion"] == package_version), None)
    if not selected:
        raise HTTPException(409, "账号包或商品目录已变化，请重新核对")
    keys = set(map(str, observation_ids))
    records = [o for o in selected["observations"] if o["id"] in keys]
    if len(records) != len(keys) or any(o["state"] != "confirmed" for o in records):
        raise HTTPException(409, "价格或库存未确认、已过期或已有更新，请换用有效观察")
    text = "；".join(sentence(o) for o in records) + "。"
    # Selection hints describe the picker, not the immutable citation.
    selected.pop("activePackage")
    selected.pop("runPackage")
    body["catalogClaims"] = {**selected, "index": len(paragraphs), "text": text, "observations": records}
    paragraphs.append(text)
    require_current(directory, body)


def check(directory, body):
    """Reread only the referenced channels. An unrelated price change cannot block a work."""
    claims = body.get("catalogClaims")
    if not claims:
        return None
    path = directory.root / "accounts.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.execute("BEGIN")
        return check_in(db, body, account_catalog.now())


def check_in(db, body, at):
    claims = body["catalogClaims"]
    issues = []
    if body["paragraphs"][claims["index"]:] != [claims["text"]]:
        issues.append("目录引用段落已变化")
    row = db.execute("SELECT body FROM catalog_version WHERE product=? AND version=?",
                     (claims["productId"], claims["catalogVersion"])).fetchone()
    snapshot = json.loads(row[0]) if row else {}
    if not any(v["variantId"] == claims["variantId"] and v["version"] == claims["factVersion"]
               for v in snapshot.get("variants", [])):
        issues.append("目录版本或商品变体待核对")
    latest = {}
    for row in db.execute("""SELECT o.body,c.body FROM catalog_observation o
            LEFT JOIN catalog_confirmation c ON c.observation=o.id WHERE o.variant=?
            ORDER BY json_extract(o.body,'$.observedAt') DESC,o.rowid DESC""", (claims["variantId"],)):
        value = json.loads(row[0])
        latest.setdefault((value["channel"].casefold(), value["kind"]),
                          (value, json.loads(row[1]) if row[1] else None))
    for item in claims["observations"]:
        current, confirmed = latest.get((item["channel"].casefold(), item["kind"]), ({}, None))
        if item["id"] not in snapshot.get("observationIds", []) or current.get("id") != item["id"]:
            if current and current["id"] != item["id"]:
                status = ("缺少数值" if not current["value"] else "已过期" if current["validUntil"] <= at
                          else "已确认" if confirmed else "待确认")
                replacement = sentence(current) if current["value"] else current["missingReason"]
                issues.append(f"{sentence(item)} 已更正为 {replacement}（{status}）")
            else:
                issues.append(sentence(item) + " 原引用已失效")
        elif confirmed != item["confirmation"] or any(item.get(k) != v for k, v in current.items()):
            issues.append(sentence(item) + " 的来源或确认记录已变化")
        elif item["validUntil"] <= at:
            issues.append(sentence(item) + " 已过期")
    return dict(ready=not issues, issues=issues, checkedAt=at)


def require_current(directory, body):
    result = check(directory, body)
    if result and not result["ready"]:
        raise HTTPException(409, "；".join(result["issues"]) + "。请修订目录引用并重新审阅")


def references(directory, account, product):
    """Find exact citations including earlier deliveries without deducing use from text."""
    ledger = directory.root / "signals.sqlite3"
    if not ledger.is_file():
        return []
    path = directory.root / "accounts.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS works", (ledger.resolve().as_uri() + "?mode=ro",))
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM works.sqlite_master WHERE type='table'")}
        if not {"creative_version", "work_ref"} <= tables:
            return []
        handed = set()
        if {"manual_delivery", "manual_delivery_event"} <= tables:
            handed = {r[0] for r in db.execute("""SELECT DISTINCT d.version FROM works.manual_delivery d
                JOIN works.manual_delivery_event e ON e.delivery=d.id AND e.action='handoff' WHERE d.account=?""",
                (account,))}
        at = account_catalog.now()
        items = []
        for row in db.execute("""SELECT v.id,v.work,v.number,v.body,w.campaign,
                NOT EXISTS (SELECT 1 FROM works.creative_version n
                    WHERE n.work=v.work AND n.number>v.number) AS current
                FROM works.creative_version v JOIN works.work_ref w ON w.id=v.work
                WHERE v.account=? AND json_extract(v.body,'$.catalogClaims.productId')=?
                ORDER BY current DESC,v.rowid DESC""", (account, product)):
            body = json.loads(row["body"])
            claims = body["catalogClaims"]
            status = check_in(db, body, at)
            items.append(dict(workId=row["work"], versionId=row["id"], number=row["number"],
                              campaignId=row["campaign"], head=bool(row["current"]), title=body["title"],
                              handed=row["id"] in handed, variantId=claims["variantId"],
                              catalogVersion=claims["catalogVersion"], packageVersion=claims["packageVersion"],
                              paragraph=claims["index"] + 1, text=claims["text"],
                              observationIds=[o["id"] for o in claims["observations"]], issues=status["issues"]))
        return items
