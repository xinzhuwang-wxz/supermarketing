"""Operator-reviewed imports and attribution against the existing observation ledger."""

import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
import json
import re
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from .feedback_observations import (
    METRICS, Observation, checksum, latest_observations, observation_position, rehearsal_deliveries,
)


class ImportSheet(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    accountId: UUID
    bindingGeneration: StrictInt = Field(ge=0)
    actor: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=2_000_000)
    assignments: dict[str, UUID] = Field(default_factory=dict, max_length=500)
    confirmation: str = Field(default="", pattern="^([a-f0-9]{64})?$")


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    bindingGeneration: StrictInt = Field(ge=0)
    observationId: UUID
    publicationId: UUID
    actor: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=2000)
    supersedes: str = Field(default="", max_length=180)


HEADERS = {
    "账号编号": "accountId", "来源事件编号": "eventId", "事件编号": "eventId", "快照编号": "publicationId",
    "作品链接": "externalRef", "平台作品编号": "externalRef", "外部标识": "externalRef",
    "归属": "scope", "指标": "metric", "数值": "value", "曝光分母": "denominatorValue",
    "窗口开始": "windowStart", "窗口结束": "windowEnd", "观察时间": "observedAt",
    "来源接收时间": "sourceReceivedAt", "来源": "source", "来源凭据": "evidence",
    "修订号": "revision", "被更正事件": "supersedes", "更正原因": "reason", "缺失原因": "missingReason",
}
LABELS = {**{v["name"]: k for k, v in METRICS.items()}, "阅读": "views", "曝光": "impressions",
          "有效问题": "valid_questions", "粉丝": "followers", "互动次数": "engagement_rate"}
WIDE = {"播放量": "plays", "点赞量": "work_likes", "收藏量": "saves",
        "实际成本": "cost_fen", "实际收入": "revenue_fen",
        "阅读量": "views", "曝光量": "impressions", "有效问题数": "valid_questions",
        "账号粉丝数": "followers", "互动次数": "engagement_rate"}
DATES = ("windowStart", "windowEnd", "observedAt", "sourceReceivedAt")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段重复")
    return obj


def parse_sheet(text):
    if len(text.encode()) > 2_000_000:
        raise ValueError("请拆分为 2 MB 以内的批次")
    text = text.lstrip("\ufeff").strip("\r\n")
    if text.lstrip().startswith(("[", "{")):
        try:
            rows = json.loads(text, object_pairs_hook=_unique)
        except (json.JSONDecodeError, RecursionError):
            raise ValueError("请核对 JSON 数组格式") from None
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("JSON 须为观察对象数组")
        return [(str(i), r) for i, r in enumerate(rows, 1)]
    if not text.strip():
        raise ValueError("请先粘贴表格或选择文件")
    reader = csv.reader(StringIO(text, newline=""), delimiter="\t" if "\t" in text.splitlines()[0] else ",", strict=True)
    headers = [HEADERS.get(h.strip(), h.strip()) for h in next(reader)]
    if len(headers) != len(set(headers)):
        raise ValueError("表头重复，请每列只保留一个字段")
    unknown = set(headers) - set(Observation.model_fields) - WIDE.keys()
    if unknown:
        raise ValueError("请核对表头：" + "、".join(sorted(unknown))[:180])
    wide = [key for key in headers if key in WIDE]
    if wide and ("metric" in headers or "value" in headers):
        raise ValueError("请分开导入多指标列与逐条指标表")
    if "eventId" not in headers:
        raise ValueError("缺少来源事件编号列")
    result = []
    for cells in reader:
        if not any(v.strip() for v in cells):
            continue
        if len(cells) != len(headers):
            raise ValueError(f"第 {reader.line_num} 行列数与表头不一致")
        row = dict(zip(headers, (v.strip() for v in cells)))
        for key in wide or [None]:
            current = {k: v for k, v in row.items() if k not in wide}
            label = str(reader.line_num)
            if key:
                metric = WIDE[key]
                label += " · " + key
                current.update(metric=metric, value=row[key])
                for field in ("eventId", "supersedes"):
                    if current.get(field):
                        current[field] += ":" + metric
                if metric != "engagement_rate":
                    current.pop("denominatorValue", None)
                if current["value"] and (metric != "engagement_rate" or current.get("denominatorValue")):
                    current.pop("missingReason", None)
            result.append((label, current))
        if len(result) > 500:
            break
    return result


def _date(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}[-/]\d\d[-/]\d\d[ T]\d\d:\d\d", value):
        raise ValueError("时间须含日期和时分")
    try:
        date = datetime.fromisoformat(value.replace("/", "-"))
    except ValueError:
        raise ValueError("请核对日期、时间和时区") from None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone(timedelta(hours=8)))
    try:
        date.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("日期超出支持的范围") from None
    return date


def normalize(raw, account):
    row = dict(raw)
    row.setdefault("accountId", account)
    if str(row["accountId"]) != account:
        raise ValueError("不是当前经营账号")
    for key in ("publicationId", "sourceReceivedAt", "revision", "source", "scope"):
        if row.get(key) == "":
            row.pop(key)
    for key in ("value", "denominatorValue", "revision"):
        if isinstance(row.get(key), str):
            value = row[key]
            if value and not re.fullmatch("[0-9]{1,16}", value):
                raise ValueError("数值、分母与修订号请填写非负整数，缺数留空")
            row[key] = int(value) if value else None
    for key in DATES:
        if row.get(key) is not None:
            row[key] = _date(row[key])
    row.setdefault("source", "import")
    row.setdefault("revision", 1)
    for key, labels in (("scope", {"作品": "work", "账号": "account", "账号汇总": "account", "未映射": "unmapped"}),
                        ("source", {"人工": "manual", "导入": "import", "演练": "simulation", "本地演练": "simulation",
                                    "人工记录": "manual", "来源导入": "import"}), ("metric", LABELS)):
        if isinstance(row.get(key), str):
            row[key] = labels.get(row[key], row[key])
    return row


def _publications(db, account):
    rehearsals = rehearsal_deliveries(db, account)
    publications = {r[0]: json.loads(r[1]) for r in db.execute(
        "SELECT id,body FROM feedback_publication WHERE account=? UNION ALL "
        "SELECT id,body FROM feedback_operation_publication WHERE account=? UNION ALL "
        "SELECT id,body FROM feedback_manuscript_publication WHERE account=?", (account,) * 3
    )}


    for pub in publications.values():
        if pub.get("deliveryId") in rehearsals and pub.get("source") != "simulation":
            raise HTTPException(409, "交付标记与作品快照来源不一致，请先核对")
    return publications


def matches(store, publications, ref, source):
    if not ref:
        return []
    keys = {}
    matched = []
    for key, pub in publications.items():
        if ref == pub.get("platformWorkId") or ref == pub.get("workLink"):
            matched.append(key)
        elif ref.startswith(("https://", "http://")) and pub.get("workLink"):
            platform = pub["platform"]
            if platform not in keys:
                try:
                    keys[platform] = store.work_key(platform, ref)
                except (ValueError, HTTPException):
                    keys[platform] = None
            if keys[platform] and keys[platform] == store.work_key(platform, pub["workLink"]):
                matched.append(key)
    simulated = [key for key in matched if publications[key].get("source") == "simulation"]
    if source == "simulation":
        # A rehearsal observation on a real work is allowed only as rehearsal evidence.
        return simulated or matched
    actual = [key for key in matched if publications[key].get("source") != "simulation"]
    if simulated and not actual:
        raise HTTPException(409, "该链接仅对应演练快照，请核对链接或将来源改为演练")
    return actual


def resolve(store, publications, row, choice):
    ref = row.get("externalRef") or ""
    if not isinstance(ref, str):
        raise ValueError("请将外部编号按文本保存")
    options = matches(store, publications, ref, row.get("source"))
    assigned = row.get("publicationId")
    if assigned and (not isinstance(assigned, str) or assigned not in publications):
        raise ValueError("当前账号找不到指定的作品快照")
    if choice and (assigned or not ref or row.get("scope") == "account"):
        raise ValueError("请先核对原作品归属")
    pid = str(choice) if choice else assigned
    if pid and (pid not in publications or options and pid not in options):
        raise ValueError("作品编号与原链接或演练来源不一致")
    if pid and publications[pid].get("source") == "simulation" and row.get("source") != "simulation":
        raise ValueError("演练快照请明确填写演练来源")
    if row.get("scope") == "account":
        if ref or assigned:
            raise ValueError("账号汇总不能指定作品")
        return
    if not pid and row.get("scope") != "unmapped" and len(options) == 1:
        pid = options[0]
    if not pid and not ref:
        raise ValueError("请填写作品链接或快照编号，账号汇总请明确填写归属")
    if assigned and row.get("scope") not in (None, "work"):
        raise ValueError("快照编号与归属不一致")
    if row.get("scope") not in (None, "work", "unmapped"):
        raise ValueError("无法识别观察归属")
    row.update(scope="work" if pid else "unmapped", publicationId=pid)


def _error_message(error):
    if isinstance(error, HTTPException):
        return str(error.detail)
    if isinstance(error, ValidationError):
        error = error.errors()[0]
        if error["type"] == "value_error":
            return error["msg"].removeprefix("Value error, ")
        name = str(error["loc"][-1]) if error["loc"] else ""
        field = next((label for label, key in HEADERS.items() if name == key), name)
        return "请核对" + field + ("，此项必填" if error["type"] == "missing" else "的格式与取值")
    return str(error)


def import_sheet(store, account, sheet, delivery_id, verify):
    if not sheet.actor.strip():
        raise HTTPException(422, "请填写导入人")
    try:
        rows = parse_sheet(sheet.text)
    except (csv.Error, ValueError, StopIteration) as error:
        raise HTTPException(422, str(error) or "表格格式无法识别") from None
    if not 1 <= len(rows) <= 500:
        raise HTTPException(422, "每次请导入 1 至 500 条指标观察，多个指标列会逐项计数")
    if sheet.assignments.keys() - {label for label, _ in rows}:
        raise HTTPException(409, "表格行已变化，请重新选择作品")
    digest = sha256(sheet.text.encode()).hexdigest()
    preview, signatures, changed = [], [], {}
    errors = 0
    with store.db() as db:
        publications = _publications(db, account)
        db.execute("SAVEPOINT import_preview")
        for label, raw in rows:
            row = {"row": label}
            preview.append(row)
            db.execute("SAVEPOINT candidate")
            try:
                item = normalize(raw, account)
                choice = sheet.assignments.get(label)
                row["canAssign"] = bool(item.get("externalRef") and not item.get("publicationId"))
                resolve(store, publications, item, choice)
                obs = Observation.model_validate(item)
                if obs.observedAt < obs.windowEnd:
                    raise ValueError("观察时间不能早于窗口结束")
                if (obs.value is None or obs.metric == "engagement_rate" and obs.denominatorValue is None) and not obs.missingReason:
                    raise ValueError("缺数请填写缺失原因，真实零值请填 0")
                pub = publications.get(str(obs.publicationId), {})
                if pub and pub.get("bindingGeneration") not in (None, sheet.bindingGeneration):
                    raise ValueError("快照属于旧绑定代次，请核查来源")
                received = obs.sourceReceivedAt
                row.update(eventId=obs.eventId, revision=obs.revision, scope=obs.scope, metric=obs.metric,
                           value=obs.value, denominator=obs.denominatorValue, missingReason=obs.missingReason,
                           receiptLate=bool(received and received > obs.windowEnd), source=obs.source,
                           start=obs.windowStart.isoformat(), end=obs.windowEnd.isoformat(), evidence=obs.evidence,
                           observed=obs.observedAt.isoformat(), received=received.isoformat() if received else None,
                           supersedes=obs.supersedes, reason=obs.reason, externalRef=obs.externalRef,
                           publicationId=pub.get("publicationId"), title=pub.get("actualTitle"))
                result = store._observe(db, account, obs, delivery_id=delivery_id, defer_report=True, import_context={
                    "importReceipt": {"actor": sheet.actor.strip(), "sheetSha256": digest, "row": label,
                                      "bindingGeneration": sheet.bindingGeneration, "selected": bool(choice)}
                })
                body = result["observation"]
                row.update(duplicate=result["duplicate"], basis=body["observationBasis"])
                signatures.append([body["inputSignature"], body.get("publicationSha256"), body["observationBasis"]])
                if not result["duplicate"] and obs.scope != "unmapped":
                    legacy = checksum([account, obs.scope, obs.metric, body["windowStart"], body["windowEnd"]])
                    changed[(checksum([legacy, body["observationBasis"]]), legacy)] = body
            except (HTTPException, ValueError) as error:
                db.execute("ROLLBACK TO candidate")
                row["error"] = _error_message(error)
                errors += 1
            finally:
                db.execute("RELEASE candidate")
        token = checksum([account, sheet.bindingGeneration, str(delivery_id), sheet.actor.strip(), digest,
                          sheet.model_dump(mode="json")["assignments"], signatures])
        verify()
        if not sheet.confirmation:
            db.execute("ROLLBACK TO import_preview")
            return {"rows": preview, "errors": errors, "confirmation": "" if errors else token, "sheetSha256": digest}
        if errors or token != sheet.confirmation:
            raise HTTPException(409, "表格、关联或原记录已变化，整批未提交，请重新预览")
        reports = [store.report(db, account, key, legacy, body, latest_observations(db, account, (key, legacy)))
                   for (key, legacy), body in changed.items()]
        verify()
        db.execute("RELEASE import_preview")
    duplicates = sum(row["duplicate"] for row in preview)
    return {"accepted": len(rows) - duplicates, "duplicates": duplicates,
            "unmapped": sum(row["scope"] == "unmapped" and not row["duplicate"] for row in preview),
            "reportIds": [report["reportId"] for report in reports], "sheetSha256": digest}


def assign(store, account, req, verify):
    with store.db() as db:
        original = db.execute("SELECT * FROM feedback_observation WHERE account=? AND id=?",
                              (account, str(req.observationId))).fetchone()
        if not original:
            raise HTTPException(404, "当前账号未找到原记录")
        item = json.loads(original["body"])
        if item["scope"] != "unmapped" or checksum(item) != original["digest"] or item["metric"] == "followers":
            raise HTTPException(409, "请核对未映射的原作品指标")
        mapping = {"observationId": item["observationId"], "eventId": item["eventId"], "actor": req.actor,
                   "bindingGeneration": req.bindingGeneration, "reason": req.reason}
        event = "mapped-" + item["observationId"]
        replay = db.execute("SELECT body FROM feedback_observation WHERE account=? AND event=?", (account, event)).fetchone()
        if replay:
            saved = json.loads(replay[0])
            if (saved.get("mappedFrom") != mapping or saved["publicationId"] != str(req.publicationId)
                    or saved.get("supersedes") != req.supersedes):
                raise HTTPException(409, "原观察已关联，请刷新核对原结果")
            return {"duplicate": True, "publicationId": saved["publicationId"]}
        legacy = checksum([account, "unmapped", item["metric"], item["windowStart"], item["windowEnd"]])
        current = latest_observations(db, account, (original["report_key"], legacy))
        if current[observation_position(item, None)][1]["observationId"] != item["observationId"]:
            raise HTTPException(409, "原记录已更正，请选择最新一版")
        pub = store.publication(db, account, req.publicationId)
        if (pub.get("bindingGeneration") not in (None, req.bindingGeneration)
                or item.get("importReceipt", {}).get("bindingGeneration", req.bindingGeneration) != req.bindingGeneration):
            raise HTTPException(409, "原记录与当前绑定代次不一致")
        if pub["source"] == "simulation" and item["source"] != "simulation":
            raise HTTPException(409, "实际观察不能关联演练作品")
        options = matches(store, _publications(db, account), item["externalRef"], item["source"])
        if options and str(req.publicationId) not in options:
            raise HTTPException(409, "原链接已指向其他快照，请核对")
        data = {k: item[k] for k in Observation.model_fields if k in item}
        data.update(scope="work", publicationId=str(req.publicationId), deliveryId=pub.get("deliveryId"))
        legacy = checksum([account, "work", item["metric"], item["windowStart"], item["windowEnd"]])
        position = observation_position(data, pub["source"])
        current = latest_observations(db, account, (checksum([legacy, position[0]]), legacy))
        latest = current[position][1] if position in current else None
        if (latest["eventId"] if latest else "") != req.supersedes:
            raise HTTPException(409, "目标窗口已有观察或已变化，请核对最新事件后再确认")
        data.pop("deliveryId")
        data.update(eventId=event, supersedes=req.supersedes, revision=latest["revision"] + 1 if latest else 1,
                    reason=req.reason)
        result = store._observe(db, account, Observation.model_validate(data), import_context={"mappedFrom": mapping})
        verify()
        return {"publicationId": pub["publicationId"], **result}
