"""Project a publication onto its delivered version, never the latest draft."""

import json
from uuid import UUID

from fastapi import HTTPException, Request

from . import asset_knowledge, creative_lineage, sku_library
from .feedback_learning import rework


def context(store, account, generation, pid):
    creatives = store.deliveries.creatives
    with store.db() as db:
        pub = store.publication(db, account, pid)
        if pub.get("bindingGeneration") != generation or not pub.get("versionId"):
            raise HTTPException(409, "请核对原作品版本与账号代次")
        row = creatives.row(db, pub["versionId"])
        if row["account"] != account or row["work"] != pub["workId"]:
            raise HTTPException(409, "无法核实原交付与作品归属")
        body = json.loads(row["body"])
        changes, summary = rework(db, account, row)
    detail = creative_lineage.inspect(creatives, account, pub["versionId"])
    publication = next(
        (
            p
            for delivery in detail["deliveries"]
            if delivery["aligned"] and delivery["deliveryId"] == pub["deliveryId"]
            for p in delivery["publications"]
            if p["publicationId"] == str(pid)
        ),
        None,
    )
    if not publication:
        raise HTTPException(409, "交接包与原作品版本不一致")
    uses = detail["uses"]
    if any(item["state"] == "available" for item in uses):
        with sku_library.connect(store.directory.root) as assets:
            for item in uses:
                if item["state"] != "available":
                    continue
                aid = item["assetId"]
                try:
                    sku_library.allow(assets, aid, "production", account)
                    item["production"] = True
                except HTTPException:
                    item["production"] = False
                item["history"] = [
                    dict(
                        purpose=r["purpose"],
                        decision=r["decision"],
                        state=r["state"],
                        revision=r["revision"],
                        reason=r["reason"],
                    )
                    for r in asset_knowledge.assessments(
                        assets, aid, account, generation, history=True
                    )
                    if r["usage"] == "research" and r["fragment"] == item["fragment"]
                ]
    return dict(
        versionId=pub["versionId"],
        number=row["number"],
        packageVersion=detail["packageVersion"],
        method=body.get("method"),
        run=row["run"],
        uses=uses,
        publication=publication,
        changes=len(changes),
        summary=summary,
        minutes=sum(r.get("minutes") or 0 for r in body.get("coverage", [])),
        checks=[
            r["evidence"]
            for r in body.get("acceptancePlan", [])
            if r.get("passed") is True and r.get("evidence")
        ],
    )


def routes(router, store, actor, verify):
    @router.get("/attribution/{pid}")
    def get(pid: UUID, request: Request, accountId: UUID, generation: int):
        account = actor(request, accountId)
        verify(request, account, generation)
        result = context(store, account, generation, pid)
        verify(request, account, generation)
        return result
