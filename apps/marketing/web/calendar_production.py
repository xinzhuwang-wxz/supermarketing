"""Read-only lineage for work whose body handoff names its source manuscript."""

from hashlib import sha256
import json
import re

from fastapi import HTTPException

from easel.scheduled_effects import ScheduleStore
from web.manuscripts import ManuscriptAPI


def production_trace(web, manager, account, key, request):
    calendar = ScheduleStore(web.OPERATING_ACCOUNTS)
    with calendar.db() as db:
        entry = calendar.entry(db, key, account)
        row = calendar.view(db, entry)
    generation = manager.service.account(account)
    if not account or row["generation"] != generation:
        raise HTTPException(409, "原账号绑定已变化，请按原排期核对")
    with calendar.creatives.db() as db:
        version = calendar.creatives.row(db, row["versionId"])
        if (version["account"], version["work"]) != (account, row["workId"]):
            raise HTTPException(403, "组版归属不符")
        content = json.loads(version["body"])
        calendar.creatives.valid(account, content)
    body = next((node for node in content.get("coverage", [])
                 if node["key"] == "body" and node["state"] == "adopted"), {})
    ids = re.findall(r"(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])", body.get("changes") or "")
    if len(ids) != 1:
        raise HTTPException(404, "未记录唯一稿号。交接正文时可在修改说明中填写原稿编号。")
    mid = ids[0]
    api = ManuscriptAPI(web)
    with api._store() as store:
        item = store.get(mid)
        api._require_owner(item, request)
    receipt = item.get("creationReceipt", {})
    text = item.get("body", "")
    if (item.get("source") != "Skills Flow" or item.get("sourceBlock")
            or receipt.get("accountId") != account or receipt.get("bindingGeneration") != generation
            or receipt.get("platform") != row["platform"] or not text or text not in content["paragraphs"]
            or body["artifact"]["sha256"] != sha256(text.encode()).hexdigest()):
        raise HTTPException(409, "稿库原文、采用的正文或账号范围不一致")
    data = manager.get(account, receipt["flowId"])
    for record in data["rounds"]:
        if (record["runId"] == receipt["runId"] and record["version"] == receipt["flowVersion"]
                and record["bindingGeneration"] == generation and record["source"] == "dsh"
                and record["status"] == "completed" and mid in record["newIds"]):
            return dict(
                flowId=data["flowId"], name=data["flowName"], roundId=record["id"],
                runId=record["runId"], deliveries=record["deliveries"], manuscriptId=mid,
                actionId=receipt["actionId"], bodySha256=body["artifact"]["sha256"],
                reviewId=row["reviewId"], operationId=row["operationId"],
            )
    raise HTTPException(409, "尚未核到对应的定时生产轮和入库回执")
