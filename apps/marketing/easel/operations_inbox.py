"""Read-only operational projections. No channel calls, job recovery, or replay."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from fastapi import HTTPException

from easel import effect_recovery
from easel.harnesses.base import HarnessError
from easel.operating_model import RECORDS
from easel.dispatch_authority import has_table
from easel.read_ledger import ledger as ledger
from easel.publication_evidence import douyin_access, publication_evidence
from easel.publish_operations import OperationStateError, verified_payload
from easel.manuscripts import Manuscripts
from easel.manuscript_projection import calendar_view, missing_cover, original_scope, source_issues
from easel.feedback_observations import latest_observations
from easel.media_tasks import MediaTasks


def when(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return value or ""


def row(
    kind,
    key,
    label,
    status,
    effect,
    action,
    target,
    *,
    operation="",
    revision="",
    at=None,
    request="",
    platform="",
    reference="",
    generation=None,
    context=None,
):
    return {
        "kind": kind,
        "domain": RECORDS[kind].owner.value,
        "id": str(key),
        "title": label,
        "status": status,
        "result": effect,
        "next": action,
        "target": target,
        "operationId": operation or "",
        "revision": str(revision) if revision is not None else "",
        "requestId": request or "",
        "at": when(at),
        "platform": platform or "",
        "reference": reference or "",
        "generation": generation,
        "context": {k: str(v) for k, v in (context or {}).items() if v},
    }


def radar(web, account):
    # Radar.overview() also deletes expired leads. This view needs only the latest check.
    service = web._RADAR.for_account(account)
    if service.scopes:
        service.scopes.check_owner(service)
    if service.lock.locked():
        yield row(
            "radar",
            "current",
            "潜客雷达",
            "running",
            "正在检查监控目标",
            "查看本轮进度",
            "#/leadRadar",
        )
    with ledger(service.path, "accounts") as db:
        if db is None:
            return
        for item in db.execute(
            "SELECT id,platform,enabled,status,checked FROM accounts"
        ):
            state = item["status"]
            status, effect = {
                "ready": ("done", "已完成检查"),
                "pending": ("queued", "尚未检查"),
                "partial": ("waiting", "仅获取部分内容"),
                "blocked": ("waiting", "来源受限"),
                "failure": ("failed", "检查失败"),
            }.get(state, ("waiting", "请核对来源状态"))
            if not item["enabled"]:
                status, effect = "stopped", "已暂停监控"
            yield row(
                "radar",
                item["id"],
                f"雷达目标 {item['id']}",
                status,
                effect,
                "查看监控目标与检查记录",
                "#/leadRadar",
                at=item["checked"],
                platform=item["platform"],
            )


def media(web, account):
    inventory = MediaTasks(
        web.PROJECT_ROOT, web.OUTPUTS_DIR, web.OPERATING_ACCOUNTS.root
    ).inventory(readonly=True, account=account, named_only=bool(account))
    for item in inventory["items"]:
        state, result = {
            "completed": ("done", "已生成媒体文件"),
            "checking": ("running", "正在检查原请求"),
            "available": ("waiting", "等待接续"),
            "retryable": ("failed", "任务未完成，需检查原记录"),
            "outcome_unknown": ("unknown", "供应方是否受理、是否计费待核实"),
        }.get(item["status"], ("unknown", "原任务结果待核实"))
        yield row(
            "media",
            item["id"],
            item.get("targetName") or item["project"] or "媒体任务",
            state,
            result,
            "核对供应方回执与费用" if state == "unknown" else "查看媒体任务",
            "#/outputs",
            operation=item["id"],
        )
    if inventory["unavailableCount"]:
        raise ValueError("Some task records could not be read")


def art(web, account):
    with ledger(
        web.OPERATING_ACCOUNTS.root / "accounts.sqlite3", "manuscript_art"
    ) as db:
        if db is None:
            return
        for item in db.execute(
            "SELECT operation_id,scope,state,started,finished FROM manuscript_art"
        ):
            scope = json.loads(item["scope"])
            if scope.get("accountId", "") != account:
                continue
            state, result = {
                "succeeded": ("done", "生成完成，采用与审核另行确认"),
                "rejected": ("failed", "供应方已拒绝"),
            }.get(item["state"], ("unknown", "出图结果与计费待核实"))
            original = scope.get("subjectId") or ""
            revision = str(scope.get("revision") or "")
            variant = revision.partition("-")[0]
            link = "#/outputs"
            if re.fullmatch("[a-f0-9]{32}", original):
                link = "#/manuscripts/" + original
                if re.fullmatch("[a-f0-9]{32}", variant):
                    link += "/" + variant
            yield row(
                "art",
                item["operation_id"],
                "稿件插图",
                state,
                result,
                "核对原图和出图回执",
                link,
                operation=item["operation_id"],
                revision=revision,
                platform=scope.get("platform"),
                at=item["finished"] or item["started"],
                reference=original,
            )


def publication(web, account):
    yield from publication_rows(web._publish_store(), web.OPERATING_ACCOUNTS, account)


def publication_rows(store, directory, account, *, binding=None):
    """Share request verification and receipt redaction with the selected channel."""
    current = directory.get(account) if account else None
    if binding is not None and (
        not current or not current["bound"] or current["accountId"] != binding["accountId"]
        or current["platform"] != binding["platform"]
        or current["bindingGeneration"] != binding["bindingGeneration"]
        or current["subject"] != binding["subject"]
    ):
        return
    fingerprint = None
    if current and current["bound"] and current["platform"] == "wechat-oa":
        access = directory.binding_status(account, current["bindingGeneration"])
        if access["state"] == "authentication" and "identity" in access["actions"]:
            fingerprint = sha256(
                ("wechat-oa:" + current["subject"]).encode()
            ).hexdigest()
    access_checked = False
    blocked = None
    omitted = False
    for path in (store.root / "operations").glob("*/operation.json"):
        if path.is_symlink() or path.parent.is_symlink():
            if binding is not None:
                continue
            raise ValueError("Unexpected operation link")
        try:
            item = store.get(path.parent.name, recover_interrupted=False)
            payload = verified_payload(item)
            stamp = item.get("updated_at") or item["created_at"]
            if type(stamp) not in (int, float) or not isinstance(item["state"], str):
                raise ValueError("Invalid publication time or state")
            at = when(stamp)
        except (HarnessError, ValueError, KeyError, OSError, TypeError, OverflowError):
            # An unverified account association must never supply a title, a link or a reminder.
            omitted = True
            continue
        if (payload.get("accountId") or "") != account:
            continue
        if current and (
            item["platform"] != current["platform"]
            or (payload.get("bindingGeneration") or 0) != current["bindingGeneration"]
        ):
            continue
        wechat = item["platform"] == "wechat-oa"
        if current and wechat and (
            not fingerprint or payload.get("wechatAccountFingerprint") != fingerprint
        ):
            continue
        draft = payload.get("draft") is True or wechat
        status, effect = {
            "prepared": ("queued", "原请求已登记，未确认递交"),
            "submitting": ("unknown", "已开始递交，最终结果待核实"),
            "unknown": ("unknown", "渠道结果未知"),
            "remote_succeeded": ("waiting", "已有远端回执，待补本地记录"),
            "success": (
                "done",
                "当时已存草稿，当前状态待核对"
                if draft
                else "已有渠道回执，公开状态另查",
            ),
            "failed": ("failed", "渠道操作失败"),
        }.get(item["state"], ("unknown", "回执状态待核实"))
        draft_receipt = None
        if draft and item["state"] in ("success", "remote_succeeded"):
            receipt = item.get("receipt")
            if not isinstance(receipt, dict):
                receipt = {}
            if current and wechat:
                generation = payload.get("bindingGeneration")
                if (
                    not fingerprint
                    or type(generation) is not int
                    or generation != current["bindingGeneration"]
                    or payload.get("wechatAccountFingerprint") != fingerprint
                    or receipt.get("accountFingerprint") != fingerprint
                ):
                    continue
            if receipt.get("draft") is True and receipt.get("success") is not False:
                draft_receipt = {}
                if item["state"] == "remote_succeeded":
                    effect = "当时已存草稿，本地记录待补记"
                if current and wechat:
                    # Browser receipts use media_id for appMsgId. Never expose a media token.
                    number = receipt.get("media_id")
                    if (
                        isinstance(number, str)
                        and re.fullmatch(r"[1-9][0-9]{0,19}", number)
                        and number != receipt.get("thumb_media_id")
                    ):
                        draft_receipt["number"] = number
                    if (
                        type(item.get("updated_at")) in (int, float)
                        and item["updated_at"] > 0
                    ):
                        draft_receipt["recordedAt"] = at
            else:
                status, effect = "unknown", "缺少可核对的存稿回执"
        task = row(
            "publication",
            item["operation_id"],
            payload.get("title") if isinstance(payload.get("title"), str) and payload["title"] else "历史发布",
            status,
            effect,
            "用操作编号核对原回执",
            "#/publish",
            operation=item["operation_id"],
            platform=item["platform"],
            at=at,
            generation=payload.get("bindingGeneration"),
        )
        if draft_receipt is not None:
            task["draftReceipt"] = draft_receipt
        if item["state"] == "unknown":
            task["receiptPending"] = True
        if (not current and item["state"] == "unknown") or (
            current and current["bound"] and item["platform"] == "douyin"
            and (item["state"] == "unknown" or item.get("publicationObservation")
                 or (isinstance(item.get("receipt"), dict) and item["receipt"].get("publicationObservation")))
        ):
            if current and not access_checked:
                blocked = douyin_access(directory, current)
                access_checked = True
            evidence = publication_evidence(item, named=bool(current), blocked=blocked)
            task["historyEvidence"] = evidence
            task["context"].update({
                "作品线索": "有作品号" if evidence["hasWorkId"] else "无作品号",
                "历史观测": evidence["observation"],
                "观测来源": evidence["source"],
                "观测时间": evidence["observedAt"] or "未记录",
                "查回条件": evidence.get("access", "待核对原登录账号"),
                "下一步": evidence["next"],
            })
        yield task
    if omitted and not account:
        raise OperationStateError("部分发布记录缺少可核对的归属或摘要")


def calendar(web, account):
    for item in web._read_schedule():
        if (item.get("accountId") or "") != account or item.get("kind") == "event":
            continue
        date = item["date"]
        status, effect = {
            "idea": ("queued", "已登记选题"),
            "draft": ("waiting", "本地草稿"),
            "published": ("done", "日历已登记发布，公开状态另查"),
            "scheduled": ("queued", "已排期，等待执行"),
        }.get(item["status"], ("unknown", "日历状态待核实"))
        yield row(
            "calendar",
            item["id"],
            item["title"],
            status,
            effect,
            "查看当日安排",
            "#/calendar/day/" + date.replace("/", "-"),
            context={
                "选题": item.get("ideaId"),
                "原稿": item.get("manuscriptId"),
                "平台稿": item.get("manuscriptVariantId"),
                "活动": item.get("campaignId"),
                "工作": item.get("workId"),
            },
            operation=item.get("operation_id"),
            platform=item.get("platform"),
            at=date,
            revision=item.get("manuscriptRevision"),
        )


def _checks(item, variant, account, generation):
    """Use saved checks only. Never re-run media inspection or independent review during listing."""

    meta = item.get("metadata") or {}
    contract = variant.get("generationContract") or {}
    report = variant.get("generationReport") or {}
    if contract.get("accountId") and (
        contract["accountId"] != account
        or contract.get("bindingGeneration") != generation
    ):
        return {"scope": "请核对本版账号和绑定"}
    checks = report.get("checks", [])
    rules = {r["id"]: r for r in contract.get("requirements", [])}
    article = variant["platform"] == "wechat-oa" and variant.get("format") == "article"
    media = variant.get("media") or []
    marked_missing = missing_cover(item, variant)
    cover = bool(media) and not marked_missing
    body_count = len(media) - int(cover)
    pending = (
        meta.get("pendingImages", [])
        if item.get("creationReceipt", {}).get("flowId")
        else []
    )
    pending_roles = {r.get("role") for r in pending if isinstance(r, dict)}
    facts = {}
    if article:
        requires_cover = marked_missing or (
            variant.get("publishTargetChosen")
            and variant.get("accountId")
            and not variant.get("manualOnly")
        )
        facts["cover"] = (
            "已选封面" if cover else "缺封面" if requires_cover else "未选封面"
        )
        facts["body"] = f"正文图 {body_count} 张"
    elif variant.get("format") == "video":
        if not media:
            facts["video"] = "未选成片"
        elif len(media) != 1 or Path(media[0]).suffix.lower() not in {".mp4", ".mov", ".webm", ".m4v"}:
            facts["video"] = "请只选一条成片"
        else:
            facts["video"] = "已选成片"
    elif variant.get("format") == "image":
        facts["images"] = f"已选 {len(media)} 张" if media else "未选图片"
    if not variant.get("body", "").strip():
        facts["copy"] = "正文待补"
    if pending_roles:
        labels = [
            "封面" if k == "cover" else "正文图"
            for k in ("cover", "body")
            if k in pending_roles
        ]
        if labels:
            facts["receipt"] = "、".join(labels) + "原回执待查"
    missing_body = 0
    for check in checks:
        if check.get("status") not in ("blocked", "review"):
            continue
        kind = check["kind"]
        rule = rules.get(check["id"], {})
        role = rule.get("role")
        minimum = rule.get("min", 0)
        if kind == "review":
            facts["review"] = "待独审"
        elif (
            check["status"] == "blocked"
            and rule.get("kind") == kind
            and check.get("mode", "hard") == rule.get("mode", "hard") == "hard"
            and kind in ("images", "placements", "role")
        ):
            if kind == "role":
                role = check.get("expected")
                minimum = 1
            if role == "cover" and minimum > 0 and not cover:
                facts["cover"] = "缺封面"
            elif article and (kind == "placements" or role == "body"):
                missing_body = max(missing_body, minimum - body_count)
                facts["body"] = "正文图位或凭据待核"
            elif article and not role and minimum > len(media):
                # The first image of an article is its cover unless explicitly omitted.
                if not cover:
                    facts["cover"] = "缺封面"
                missing_body = max(missing_body, minimum - body_count - 1)
            else:
                facts["images"] = "图片要求待核"
        elif check["status"] == "blocked":
            facts["requirements"] = "交稿检查未通过"
        else:
            facts["requirements"] = "待人工核对"
    if missing_body:
        facts["body"] = f"缺正文图 {missing_body} 张"
    return facts


def _manuscript_summary(item, account, generation):
    """Release body, revision history and generation evidence before loading the next record."""

    result = {k: item[k] for k in ("id", "source", "sourceId", "createdAt")}
    result["variants"] = []
    receipt = item.get("creationReceipt", {})
    owner = original_scope(item)
    if any(
        r.get("accountId")
        and (r["accountId"] != account or r.get("bindingGeneration", 0) != generation)
        for r in (receipt, owner)
    ):
        return result
    result["receipt"] = {
        k: receipt.get(k) for k in ("requestId", "ideaId", "flowId", "runId")
    }
    result["metadata"] = {"version": item.get("metadata", {}).get("version")}
    for variant in item["variants"]:
        if (variant.get("accountId") or "") != account or variant.get(
            "creationAccountId"
        ) not in (None, "", account):
            continue
        if (
            "editorialGeneration" in variant
            and variant["editorialGeneration"] != generation
        ):
            continue
        history = item.get("variantEdits", {}).get(variant["id"], {})
        brief = {
            k: variant.get(k)
            for k in (
                "id",
                "title",
                "platform",
                "status",
                "requestOnly",
                "revision",
                "updatedAt",
                "editorialGeneration",
                "receiptId",
                "scheduleId",
                "scheduleRevision",
                "date",
                "time",
                "url",
                "packagePath",
            )
        }
        if not brief["title"]:
            brief["title"] = item.get("title")
        brief["conflict"] = next(
            (
                c["id"]
                for c in history.get("conflicts", {}).values()
                if c["status"] == "open"
            ),
            None,
        )
        brief["checks"] = _checks(item, variant, account, generation)
        brief["recheck"] = variant["status"] == "draft" and any(
            old.get("reviewedAt")
            and old.get("id") == variant["id"]
            and old.get("platform") == variant["platform"]
            and (old.get("accountId") or "") == account
            and old.get("ownerEpoch", 0) == variant.get("ownerEpoch", 0)
            and old.get("editorialGeneration") == variant.get("editorialGeneration")
            and old["revision"] < variant["revision"]
            for old in history.get("snapshots", {}).values()
        )
        result["variants"].append(brief)
    return result


def _manuscript_step(variant, replaced, source_issue):
    state, result, action = {
        "draft": ("waiting", "待人工审核", "审核本版"),
        "reviewed": ("waiting", "审核已通过，待交付或排期", "安排交付"),
        "scheduled": ("queued", "已排期", "查看排期"),
        "handed_off": ("waiting", "已生成交接包，待回填", "回填作品链接"),
        "published": (
            "done",
            "人工回填，平台公开状态另查"
            if variant.get("url")
            else "人工登记发表，未附作品链接",
            "核对回填记录",
        ),
    }.get(variant["status"], ("unknown", "稿件状态待核实", "查回稿件"))
    facts = variant["checks"]
    if replaced:
        return "stopped", "已有新版原稿", "查看历史版本", None
    if variant["status"] == "published":
        return state, result, action, None
    if source_issue:
        return "waiting", "原稿来源待复核，已暂停交付", "核对原稿", None
    if facts.get("scope"):
        return "unknown", facts["scope"], "核对稿件归属", None
    if variant["conflict"]:
        return "waiting", "人机修改冲突，等待人工确认", "核对双方改动", None
    if variant.get("requestOnly"):
        return "waiting", "待改写", "打开改写稿", None
    if variant["status"] == "draft":
        if "receipt" in facts:
            return (
                "unknown",
                facts["receipt"],
                "核对出图回执",
                "cover" if "封面" in facts["receipt"] else "body-images",
            )
        if "video" in facts and facts["video"] != "已选成片":
            return "waiting", facts["video"], "选择成片", None
        if variant["platform"] == "kuaishou" and facts.get("images") == "未选图片":
            return "waiting", "未选图片", "选择图片", None
        if facts.get("cover") == "缺封面":
            return "waiting", "缺封面", "补封面", "cover"
        if facts.get("body", "").startswith("缺"):
            return "waiting", facts["body"], "补正文图", "body-images"
        if (
            facts.get("body", "").endswith("待核")
            or facts.get("images") == "图片要求待核"
        ):
            return "waiting", "配图要求待核", "核对配图", "body-images"
        if "copy" in facts:
            return "waiting", facts["copy"], "补充正文", None
        if "requirements" in facts:
            return "waiting", facts["requirements"], "核对交稿要求", "review"
        if "review" in facts:
            return "waiting", facts["review"], "填写独审依据", "review"
        if variant["recheck"]:
            return "waiting", "待复审", "复审本版", "review"
    return state, result, action, "review" if variant["status"] == "draft" else None


def manuscripts(web, account):

    web._require_restored_outputs()
    generation = (
        web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"] if account else None
    )
    scheduled = {
        r["id"]: r
        for r in web._read_schedule()
        if (r.get("accountId") or "") == account
    }
    records = Manuscripts(web.OUTPUTS_DIR).list(
        project=lambda item: _manuscript_summary(item, account, generation)
    )
    issues = source_issues([item for item in records if item["variants"]])
    for item in records:
        for variant in item["variants"]:
            if variant.get("scheduleId"):
                variant = calendar_view(
                    variant, scheduled.get(variant["scheduleId"])
                )
            vid = variant["id"]
            status, effect, action, focus = _manuscript_step(
                variant, item["latestId"] != item["id"], item["id"] in issues
            )
            receipt = item["receipt"]
            task = row(
                "manuscript",
                vid,
                variant["title"] or "未命名稿件",
                status,
                effect,
                action,
                f"#/manuscripts/{item['id']}/{vid}",
                context={
                    "选题": receipt["ideaId"],
                    "流程": receipt["flowId"],
                    "运行": receipt["runId"],
                    "日历": variant.get("scheduleId"),
                },
                reference=item["id"],
                revision=variant["revision"],
                platform=variant["platform"],
                operation=variant.get("receiptId"),
                at=variant.get("updatedAt"),
                generation=variant.get("editorialGeneration"),
                request=variant["conflict"] or receipt["requestId"],
            )
            task["checks"] = variant["checks"]
            if status == "waiting" and focus:
                task["checks"]["approval"] = (
                    "待复审" if variant["recheck"] else "待人工审核"
                )
            if focus:
                task["focus"] = focus
            yield task
    web._require_restored_outputs()


def delivery(web, account):
    with ledger(
        web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "manual_delivery"
    ) as db:
        if db is None:
            return
        from .feedback_observations import rehearsal_deliveries
        rehearsals = rehearsal_deliveries(db, account)
        for d in db.execute(
            "SELECT * FROM manual_delivery WHERE account=?", (account,)
        ):
            last = db.execute(
                "SELECT action,recorded_at,link FROM manual_delivery_event WHERE delivery=? ORDER BY seq DESC LIMIT 1",
                (d["id"],),
            ).fetchone()
            confirmed = last and last["action"] == "confirm"
            effect = "已生成交付包"
            if confirmed:
                effect = (
                    "已人工确认，公开状态另查"
                    if last["link"]
                    else "已人工确认，待补作品链接"
                )
            elif last:
                effect = "已交接，待确认"
            if d["id"] in rehearsals:
                effect = "演练已登记，待补演练链接" if not confirmed or not last["link"] else "演练已回填，不计入实绩"
            yield row(
                "delivery",
                d["id"],
                json.loads(d["manifest"]).get("title") or "人工作品交付",
                "done" if confirmed and last["link"] else "waiting",
                effect,
                "查看逐号作品与交付",
                "#/ideas",
                reference=d["work"],
                context={
                    "工作": d["work"],
                    "作品版本": d["version"],
                    "审核": d["review"],
                    "记录类型": "本地演练" if d["id"] in rehearsals else "",
                },
                platform=d["platform"],
                generation=d["generation"],
                at=last["recorded_at"] if last else None,
            )


def creative(web, account):
    path = web.CREATIVE_CALENDAR.root / "calendar.sqlite3"
    with ledger(path, "entry") as db:
        if db is None:
            return
        for e in db.execute("SELECT * FROM entry WHERE account=?", (account,)):
            data = json.loads(e["descriptor"])
            receipt, conflict = effect_recovery.stored_effect(db, e)
            recovery = effect_recovery.status(db, e)
            bill = recovery["billing"]
            stop = recovery.get("remoteStop") or {}
            state = e["state"]
            status, effect = {
                "scheduled": ("queued", "已排期"),
                "paused": ("waiting", "排期暂停"),
                "missed": ("failed", "已错过时间窗"),
                "dispatching": ("running", "正在递交，勿重复发送"),
                "unknown": ("unknown", "渠道结果未知"),
                "record_pending": ("unknown", "渠道回执待核对"),
                "draft": ("done", "渠道已存草稿"),
                "accepted": ("waiting", "渠道已受理，公开状态未确认"),
                "published": ("done", "渠道已确认发表"),
                "manual_delivery": ("done", "人工交接已确认"),
                "awaiting_handoff": ("waiting", "交接包已备好"),
                "not_sent": ("stopped", "未发出"),
                "superseded": ("stopped", "已改期"),
                "withdrawn": ("stopped", "已撤回"),
            }.get(state, ("unknown", "排期结果待核对"))
            if conflict or (
                not receipt and state in ("draft", "accepted", "published")
            ):
                status, effect = "unknown", "原始回执缺失或不一致"
            if (
                stop.get("cancelRequestId")
                and stop.get("channelAcknowledgement") is None
            ):
                status, effect = "unknown", "已申请停止，等待渠道确认"
            if bill["status"] == "unconfirmed" and bill["quote"] > 0:
                status, effect = "unknown", effect + "，计费待核实"
            yield row(
                "creative",
                e["id"],
                data.get("title") or "已审作品排期",
                status,
                effect,
                "核查排期及原操作",
                f"#/calendar/schedule/{account}/{e['id']}/{e['operation']}",
                operation=e["operation"],
                revision=data.get("number"),
                at=e["due"],
                request=data.get("requestId"),
                generation=data.get("generation"),
                platform=e["platform"],
                reference=data.get("versionId"),
                context={"工作": data.get("workId"), "作品版本": data.get("versionId")},
            )


RUN_STATUS = {
    "queued": ("queued", "已触发，等待执行"),
    "waiting": ("waiting", "等待人工确认"),
    "running": ("running", "执行中"),
    "completed": ("done", "执行已完成"),
    "failed": ("failed", "执行失败"),
    "cancelled": ("stopped", "已取消"),
}


def flow_link(flow, run):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", flow):
        return "#/flows"
    suffix = "/" + run if run and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", run) else ""
    return "#/flows/" + flow + suffix


def flow_names(db, account):
    # Commands are committed in order with the matching object. Only project names and
    # keys; command results can also contain whole graphs, datasets or credentials.
    current = {}
    for record in db.execute(
        """SELECT id,json_extract(body,'$.name') name FROM objects
           WHERE account=? AND kind='flow' AND json_extract(body,'$.id')=id""",
        (account,),
    ):
        current[record["id"]] = record["name"]
    names, started, latest = {}, {}, {}
    flow_for_run = {
        r[0]: r[1]
        for r in db.execute(
            "SELECT id,json_extract(body,'$.flowId') FROM objects WHERE account=? AND kind='run'",
            (account,),
        )
    }
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commands'"
    ).fetchone():
        for event in db.execute(
            """SELECT json_extract(result,'$.flow.id') fid,json_extract(result,'$.flow.name') name,
                      json_extract(result,'$.runId') rid FROM commands
               WHERE account=? AND json_valid(result) ORDER BY rowid""",
            (account,),
        ):
            if event["fid"] and event["name"]:
                names.setdefault(event["fid"], {})[event["name"]] = None
                latest[event["fid"]] = event["name"]
            if event["rid"]:
                fid = flow_for_run.get(event["rid"])
                started.setdefault((fid, event["rid"]), latest.get(fid))
    return current, names, started


def _editorial_wait(run):
    """Follow the runner's actual editorial stages; arbitrary trigger fields do not imply review."""
    if run["trial"]:
        return None
    nodes = run.get("snapshot", {}).get("nodes", {})
    for step in reversed(run["steps"]):
        if step.get("flowId") != run["flowId"]:
            continue
        kind = nodes.get(step.get("nodeId"), {}).get("kind")
        if (
            kind == "human"
            and step.get("status") == "waiting"
            and run["status"] == "waiting"
        ):
            packet = step.get("inputs", {}).get("editorial") or {}
            if packet.get("stage") != "review" or not any(
                edge["source"] == step["nodeId"]
                and nodes.get(edge["target"], {}).get("kind") == "editorial.deliver"
                for edge in run["snapshot"].get("graph", {}).get("edges", [])
            ):
                return None
            returned = len(packet.get("needsRevision") or [])
            approved = packet.get("approved") or []
            if returned:
                return "waiting", f"{returned} 篇待返修，修改后需重新独审", "查看返修稿"
            if approved:
                return (
                    "waiting",
                    f"{len(approved)} 篇待人工核对，尚未入库",
                    "核对待交稿件",
                )
            if packet.get("returned"):
                return (
                    "waiting",
                    f"{len(packet['returned'])} 篇待补件或返修",
                    "查看退回稿件",
                )
            if not packet.get("reuse"):
                return "waiting", "尚无可交稿件，待核对本轮检查", "查看交稿检查"
        if (
            kind == "editorial.review"
            and step.get("status") == "running"
            and run["status"] == "running"
        ):
            return "running", "独审进行中", "查看独审进度"
        if (
            kind in ("editorial.review", "editorial.deliver")
            and step.get("status") == "completed"
            and run["status"] == "completed"
        ):
            packet = step.get("output", {}).get("editorial") or {}
            if "returned" in packet:
                returned = packet["returned"]
                if returned:
                    return (
                        "waiting",
                        f"执行完成，{len(returned)} 篇待补件或返修",
                        "查看退回稿件",
                    )
                break
    return None


def workflows(web, account, *, diagnostics=False):
    from easel.flow_schedule import _result

    path = web.OPERATING_ACCOUNTS.root / "skills-flow.sqlite3"
    with ledger(path, "objects") as db:
        if db is None:
            return
        current, names, started = flow_names(db, account)
        for data in db.execute(
            "SELECT id,body,updated FROM objects WHERE account=? AND kind='run'",
            (account,),
        ):
            run = json.loads(data["body"])
            if run.get("accountId") != account or run["id"] != data["id"]:
                raise ValueError("Run identity mismatch")
            fid = run["flowId"]
            title = current.get(fid) or "工作流 " + fid
            status, effect = RUN_STATUS.get(
                run["status"], ("unknown", "运行结果待核实")
            )
            source = {"ui": "手动", "agent": "Agent", "schedule": "定时"}.get(
                run["source"], "本机"
            )
            steps = run["steps"]
            editorial = _editorial_wait(run)
            if editorial:
                status, effect, _ = editorial
            coverage, drafts = _result(run)
            missing = sum(ok is not True for ok in coverage.values())
            if missing:
                effect += f"，{missing} 个来源未完整获取"
                if status == "done":
                    status = "waiting"
            if run["trial"]:
                source += "试运行"
                effect += " · 预览，未写入稿库"
                drafts = {}
            else:
                effect += output_summary(len(drafts), sum(drafts.values()), status)
            action = {
                "waiting": "查看等待原因",
                "failed": "核对失败步骤",
                "unknown": "查回原运行",
            }.get(status, "查看执行步骤")
            if editorial:
                action = editorial[2]
            elif run["status"] == "waiting":
                action = "查看确认步骤"
            task = row(
                "flow",
                run["id"],
                title,
                status,
                effect,
                action,
                flow_link(fid, run["id"]),
                operation=steps[-1].get("actionId") if steps else "",
                request=run["requestId"],
                revision="" if run["trial"] else run["version"],
                at=data["updated"],
                reference=fid,
                generation=run.get("bindingGeneration"),
                context={
                    "步骤记录": str(len(steps)),
                    "步骤操作": "、".join(
                        dict.fromkeys(
                            step["actionId"] for step in steps if step.get("actionId")
                        )
                    ),
                    "启动时名称": started.get((fid, run["id"])),
                },
            )
            task.update(
                sourceLabel=source,
                aliases=[n for n in names.get(fid, []) if n != title],
                _drafts=list(drafts),
            )
            if diagnostics:
                task.update(trial=run["trial"], createdAt=run.get("createdAt"),
                            human=run["status"] == "waiting")
            yield task


def output_summary(count, reused, status):
    if count:
        return f" · 稿库回执 {count} 篇（新建 {count - reused}，复用 {reused}）"
    return " · 稿库回执 0 篇" if status in ("done", "waiting") else " · 暂无稿库回执"


def schedules(web, account):
    from easel.flow_schedule import inbox

    if (web.OPERATING_ACCOUNTS.root / "skills-flow.sqlite3").is_symlink():
        raise ValueError("Unexpected ledger link")
    for batch in inbox(web, account):
        if batch["accountId"] != account:
            raise ValueError("Schedule owner mismatch")
        status, effect = RUN_STATUS.get(batch["status"], ("unknown", "执行结果待核实"))
        receipts = batch["deliveries"]
        if "bindingGeneration" not in batch:
            effect += " · 历史记录，绑定代次未登记"
        if batch["gaps"]:
            effect += f"，{len(batch['gaps'])} 个来源待补齐"
            if status == "done":
                status = "waiting"
        if batch["source"] == "dsh":
            confirmed = sum(bool(d.get("deliveredAt")) for d in receipts)
            effect = (
                (f"已投递到会话 {confirmed} 次" if confirmed else "会话投递待核实")
                + " · "
                + effect
            )
        effect += output_summary(
            len(batch["manuscriptIds"]), len(batch.get("reusedIds", [])), status
        )
        result = row(
            "schedule",
            batch["id"],
            "工作流 " + batch["flowId"],
            status,
            effect,
            "核对原时段与运行结果",
            flow_link(batch["flowId"], batch.get("runId")),
            revision=batch["version"],
            reference=batch["flowId"],
            operation=batch.get("runId"),
            at=batch["updatedAt"],
            generation=batch.get("bindingGeneration"),
        )
        result.update(
            sourceLabel="DSH 定时投递" if batch["source"] == "dsh" else "手动开轮",
            _drafts=batch["manuscriptIds"] if "bindingGeneration" in batch else [],
            legacy="bindingGeneration" not in batch,
        )
        result["deliveries"] = [
            {
                k: d.get(k)
                for k in ("scheduleId", "scheduledAt", "deliveredAt", "messageId")
            }
            for d in receipts
        ]
        yield result


def tables(db):
    return {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def assignments(web, account):
    """Only the selected account's latest decision per opportunity, including deferrals."""
    with ledger(
        web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "allocation_decision"
    ) as db:
        if db is None:
            return
        seen = set()
        for a in db.execute(
            """SELECT d.id,d.detail,d.work,a.id allocation,a.version,a.created,a.opportunity,
                      a.campaign,a.run,w.state,w.deadline,o.signal,s.key
               FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
               JOIN opportunity o ON o.id=a.opportunity JOIN signal s ON s.id=o.signal AND s.campaign=a.campaign
               LEFT JOIN allocation_work w ON w.account=d.account AND w.id=d.work AND w.opportunity=o.id
               WHERE d.account=? ORDER BY a.version DESC""",
            (account,),
        ):
            if a["opportunity"] in seen or (a["work"] and not a["state"]):
                continue
            seen.add(a["opportunity"])
            detail = json.loads(a["detail"])
            if detail["account"] != account or not visible_signal(
                db, a["key"], account
            ):
                continue
            state = a["state"] or detail["state"]
            status, effect = {
                "waiting": ("waiting", "待补素材"),
                "deferred": ("waiting", "暂缓分配"),
                "needs_reevaluation": ("waiting", "素材已回传，待重新匹配"),
                "expired": ("stopped", "工作已过期"),
                "ready": ("queued", "已分配，执行前核对资源窗口"),
                "adopted": ("done", "已采用分配结果"),
            }.get(state, ("unknown", "分配状态待核对"))
            if state in ("waiting", "deferred") and detail.get("reason"):
                effect += " · " + detail["reason"]
            yield row(
                "allocation",
                a["id"],
                "逐号分配",
                status,
                effect,
                "核对分配",
                "#/ideas/signal/"
                + a["signal"]
                + ("/" + a["work"] if a["work"] else ""),
                at=a["created"],
                revision=a["version"],
                platform=detail["platform"],
                context={
                    "活动": a["campaign"],
                    "信号": a["signal"],
                    "机会": a["opportunity"],
                    "匹配": a["run"],
                    "分配": a["allocation"],
                    "工作": a["work"],
                    "截止": a["deadline"],
                    "缺口": detail.get("gap"),
                },
            )


def visible_signal(db, key, account):
    from easel.marketing_signals import QUESTION_PREFIX

    if not key.startswith(QUESTION_PREFIX):
        return True
    return (
        account
        and "feedback_question" in tables(db)
        and db.execute(
            "SELECT 1 FROM feedback_question WHERE account=? AND id=?",
            (account, key[len(QUESTION_PREFIX) :]),
        ).fetchone()
    )


def signals(web, account):
    from .marketing_signals import QUESTION_PREFIX, signal_owners

    with ledger(web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "signal") as db:
        if db is None:
            return
        owners = signal_owners(db)
        viewer = (account, web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"]) if owners and account else None
        allocated = set()
        if "allocation_decision" in tables(db):
            allocated = {
                r[0]
                for r in db.execute(
                    """SELECT a.opportunity FROM allocation_decision d JOIN allocation a
                   ON a.id=d.allocation WHERE d.account=?""",
                    (account,),
                )
            }
        ideas = {
            i["id"] for i in web._read_ideas() if (i.get("accountId") or "") == account
        }
        for s in db.execute(
            """SELECT s.id,s.key,s.campaign,s.work,s.source,c.idea,o.id opportunity,o.state,
                      (SELECT MAX(ordinal) FROM revision WHERE signal=s.id) revision,
                      (SELECT payload FROM revision WHERE signal=s.id ORDER BY ordinal DESC LIMIT 1) latest,
                      (SELECT MAX(received) FROM revision WHERE signal=s.id) received
               FROM signal s LEFT JOIN campaign c ON c.id=s.campaign
               LEFT JOIN opportunity o ON o.signal=s.id"""
        ):
            if s["id"] in owners and owners[s["id"]] != viewer:
                continue
            question = s["key"].startswith(QUESTION_PREFIX)
            private = s["id"] in owners or question
            if not visible_signal(db, s["key"], account):
                continue
            if (
                not private
                and s["opportunity"] not in allocated
                and s["idea"] not in ideas
                and (account or s["campaign"])
            ):
                continue
            status, effect = {
                None: ("waiting", "待确认活动归属"),
                "research": ("done", "已登记研究机会"),
                "accepted": ("done", "机会已采纳"),
                "skipped": ("stopped", "本轮已跳过"),
                "merged": ("done", "已合并至其他机会"),
                "awaiting-material": ("waiting", "待补材料"),
                "deferred": ("waiting", "已延后，待复核"),
                "closed": ("stopped", "机会已关闭"),
            }.get(s["state"], ("unknown", "机会状态待核对"))
            label = {
                "trend": "热点",
                "rss": "RSS",
                "radar": "雷达",
                "import": "导入",
                "batch": "素材批次",
                "reply": "回复",
                "feedback": "作品反馈",
            }.get(s["source"], "经营")
            # Only an explicit operator flag on the latest revision raises the
            # queue priority. Never infer urgency from third-party evidence.
            latest = json.loads(s["latest"] or "{}")
            title, action = label + "信号", "查看信号归属"
            # A question continued on the original work has no opportunity by design.
            # Read the question only after both signal and feedback owner checks above.
            if not s["opportunity"] and s["campaign"]:
                status, effect = "done", "已关联活动"
                if question and s["source"] == "reply" and s["work"] and isinstance(latest, dict):
                    if latest.get("sourceWork") == s["work"] and isinstance(latest.get("evidence"), str):
                        title = latest["evidence"][:160] or "读者问题"
                        action = "查看读者问题"
                        effect = "已关联原作品"
            urgent = isinstance(latest, dict) and status == "waiting" and latest.get("gap") == "紧急核查"
            if urgent:
                effect = "紧急核查 · " + effect
            yield row(
                "signal",
                s["id"],
                title,
                status,
                effect,
                action,
                "#/ideas/signal/" + s["id"],
                revision=s["revision"],
                at=s["received"],
                context={
                    "活动": s["campaign"],
                    "信号": s["id"],
                    "机会": s["opportunity"],
                    "优先处理": "紧急核查" if urgent else None,
                    "记录类型": "本地演练" if question and isinstance(latest, dict) and latest.get("simulation") is True else None,
                },
            )


def captures(web, account):
    with ledger(web.OPERATING_ACCOUNTS.root / "capture.sqlite3", "shot") as db:
        if db is None:
            return
        receipts = {}
        revised = set()
        if {"resource", "resource_use"} <= tables(db):
            revised = {r[0] for r in db.execute(
                "SELECT u.shot FROM resource_use u JOIN resource r ON u.id=r.id WHERE u.revision<>r.revision"
            )}
        if "capture_receipt" in tables(db):
            receipts = {
                r[0]: r[1]
                for r in db.execute(
                    "SELECT shot,MAX(accepted) FROM capture_receipt GROUP BY shot"
                )
            }
        for r in db.execute(
            """SELECT s.id,s.brief,s.body,b.status,b.start FROM shot s LEFT JOIN booking b ON b.shot=s.id"""
        ):
            shot = json.loads(r["body"])
            uses = [u for u in shot["beneficiaries"] if u["accountId"] == account]
            if not uses:
                continue
            status, effect = {
                "reserved": ("queued", "已预约，等待回传"),
                "cancelled": ("waiting", "预约已取消，待重新安排"),
            }.get(r["status"], ("waiting", "待预约拍摄"))
            if r["id"] in receipts:
                status, effect = (
                    ("done", "有已验收镜头，使用前复核授权")
                    if receipts[r["id"]]
                    else ("waiting", "回传未通过，待补拍")
                )
            if any(not u.get("workId") for u in uses):
                status, effect = "waiting", effect + " · 待关联工作"
            if r["id"] in revised and r["status"] == "reserved" and status != "done":
                status, effect = "waiting", "预约资源已变更，请核对可用时间和数量"
            yield row(
                "capture",
                r["id"],
                shot["action"],
                status,
                effect,
                "查看镜头与回传",
                "#/outputs?shot=" + r["id"],
                at=r["start"],
                context={
                    "拍摄单": r["brief"],
                    "活动": shot["campaignId"],
                    "截止": shot.get("deadline"),
                    "工作": "、".join(
                        dict.fromkeys(u["workId"] for u in uses if u.get("workId"))
                    ),
                },
            )


def work_runs(web, account):
    from . import work_run_plan

    with ledger(web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "work_run") as db:
        if db is None:
            return
        for r in db.execute(
            """SELECT r.id,r.revision,r.work,r.created,r.state,w.title,w.campaign FROM work_run r
               JOIN allocation_work a ON a.id=r.work AND a.account=r.account
               JOIN work_ref w ON w.id=a.id WHERE r.account=?""",
            (account,),
        ):
            nodes = list(
                db.execute(
                    "SELECT state,artifact FROM work_run_node WHERE run=?", (r["id"],)
                )
            )
            requests = list(
                db.execute(
                    """SELECT q.id,q.state,q.fee_status FROM work_run_request q JOIN work_run_attempt a
                   ON a.id=q.attempt WHERE a.run=? ORDER BY a.rowid""",
                    (r["id"],),
                )
            )
            states = {n["state"] for n in nodes}
            details = {}
            if "work_run_event" in tables(db):
                if r["state"] == "paused":
                    details["暂停原因"] = work_run_plan.control(db, r["id"]).get("reason")
                if r["state"] not in ("completed", "superseded"):
                    change = work_run_plan.changes(db, r)
                    if change and change["blocking"]:
                        details["简报变更"] = "请核对活动简报及受影响步骤"
            if (
                r["state"] == "awaiting_reconciliation"
                or states.intersection({"unknown", "stopping", "stop_requested"})
                or any(
                    q["state"] in ("unknown", "stop_requested")
                    or q["fee_status"] == "unknown"
                    for q in requests
                )
            ):
                status, effect = "unknown", "原请求、停止结果或费用待核实"
            elif "running" in states or any(
                q["state"] in ("dispatching", "running") for q in requests
            ):
                status, effect = "running", "节点执行中"
            elif r["state"] == "completed":
                status, effect = "done", "节点已采用，作品审稿另查"
            elif r["state"] == "superseded":
                cancelled = "work_run_event" in tables(db) and db.execute(
                    "SELECT 1 FROM work_run_event WHERE run=? AND kind='cancelled'", (r["id"],)
                ).fetchone()
                status, effect = "stopped", "已取消，保留原产物" if cancelled else "已由后续运行接手"
            elif r["state"] == "paused":
                status, effect = "waiting", "已暂停，待核对后继续"
            elif details.get("简报变更"):
                status, effect = "waiting", details["简报变更"]
            elif "failed" in states:
                status, effect = "failed", "节点失败，先核对原请求"
            elif "needs_image" in states:
                status, effect = "waiting", "等待补图，请到计划与版本回答原问题"
                for key, step in work_run_plan.settings(db, r["id"]).items():
                    if question := step.get("question"):
                        details["补图问题 " + key] = question["id"]
            elif "handoff" in states:
                status, effect = "waiting", "待提交人工结果"
            elif "complete" in states:
                status, effect = "waiting", "节点结果待采用"
            else:
                status, effect = "waiting", "待领取或继续节点"
            yield row(
                "run",
                r["id"],
                r["title"],
                status,
                effect + f" · {sum(bool(n['artifact']) for n in nodes)} 份节点产物",
                "查看执行节点",
                work_run_plan.resume_href(db, r["work"], r["id"]) or "#/ideas",
                revision=r["revision"],
                at=r["created"],
                request=requests[-1]["id"] if requests else "",
                context={
                    "活动": r["campaign"],
                    "工作": r["work"],
                    "制作运行": r["id"],
                    **details,
                    "节点请求": "、".join(q["id"] for q in requests),
                },
            )


def versions(web, account):
    from easel.creative_versions import CreativeStore

    with ledger(
        web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "creative_version"
    ) as db:
        if db is None:
            return
        for v in db.execute(
            """SELECT v.*,w.campaign FROM creative_version v JOIN allocation_work a
               ON a.account=v.account AND a.id=v.work JOIN work_ref w ON w.id=v.work WHERE v.account=?""",
            (account,),
        ):
            reviews, approved = CreativeStore.approval(db, v["id"])
            status, effect = "waiting", "待整稿审核"
            if CreativeStore.head(db, v["work"]) != v["id"]:
                status, effect = "stopped", "已有新版作品"
            elif approved:
                status, effect = "done", "已记录整稿通过，交付前复核权利"
            elif any(review["decision"] == "changes" for review in reviews):
                effect = "审阅要求修改"
            yield row(
                "version",
                v["id"],
                json.loads(v["body"])["title"],
                status,
                effect,
                "查看作品与审核",
                "#/ideas/campaign/" + v["campaign"] + "/" + v["work"] + "/" + v["id"],
                at=v["created"],
                revision=v["number"],
                context={
                    "活动": v["campaign"],
                    "工作": v["work"],
                    "制作运行": v["run"],
                    "作品版本": v["id"],
                },
            )


def feedback(web, account):
    with ledger(
        web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "feedback_publication"
    ) as db:
        if db is None:
            return
        observations = {}
        for key, (_, data) in latest_observations(db, account).items():
            observations.setdefault(data["publicationId"], []).append((key[0], data))
        publications = """SELECT id,body,1 manual FROM feedback_publication WHERE account=:account
                          UNION ALL SELECT id,body,0 FROM feedback_operation_publication WHERE account=:account"""
        if has_table(db, "feedback_manuscript_publication"):
            publications += " UNION ALL SELECT id,body,1 FROM feedback_manuscript_publication WHERE account=:account"
        for p in db.execute(publications, {"account": account}):
            pub = json.loads(p["body"])
            if pub["accountId"] != account or pub["publicationId"] != p["id"]:
                raise ValueError("Publication owner mismatch")
            rows = observations.get(p["id"], [])
            known = sum(
                basis == "observed"
                and o.get("value") is not None
                and (
                    o.get("metric") != "engagement_rate"
                    or bool(o.get("denominatorValue"))
                )
                for basis, o in rows
            )
            simulated = sum(basis == "simulation" for basis, _ in rows)
            simulation_missing = sum(
                basis == "simulation" and (observation.get("value") is None
                or (observation.get("metric") == "engagement_rate" and not observation.get("denominatorValue")))
                for basis, observation in rows
            )
            effect = "人工发表声明" if p["manual"] else "平台发布回执"
            if pub.get("source") == "simulation":
                effect += "（演练）"
            effect += (
                f" · 有值观察 {known}，演练 {simulated}，缺值 {len(rows) - known - simulated}"
                if rows
                else " · 暂无作品观察"
            )
            summary = row(
                "feedback",
                p["id"],
                pub["actualTitle"],
                "done" if known else "waiting",
                effect,
                "查看作品反馈",
                "#/improvements/publication/" + p["id"],
                at=pub["recordedAt"],
                operation=pub.get("operationId"),
                platform=pub["platform"],
                generation=pub.get("bindingGeneration"),
                context={
                    "工作": pub.get("workId"),
                    "交付": pub.get("deliveryId"),
                    "作品版本": pub.get("versionId"),
                    **({"日历稿件": pub["manuscriptVariantId"] + " v" + str(pub["manuscriptRevision"])}
                       if pub.get("manuscriptId") else {}),
                    "观察": "、".join(o["observationId"] for _, o in rows),
                },
            )
            summary["observations"] = {
                "practice": pub.get("source") == "simulation",
                "known": known, "missing": len(rows) - known - simulated,
                "simulated": simulated, "simulatedMissing": simulation_missing,
            }
            yield summary


COMMON = {
    "flow": workflows,
    "schedule": schedules,
    "manuscript": manuscripts,
    "calendar": calendar,
    "art": art,
    "publication": publication,
    "signal": signals,
}
ACCOUNT = {
    "radar": radar,
    "media": media,
    "allocation": assignments,
    "capture": captures,
    "run": work_runs,
    "version": versions,
    "delivery": delivery,
    "creative": creative,
    "feedback": feedback,
}
WORKSPACE = {"radar": radar, "media": media}


def connect_tasks(web, account, items, unavailable):
    """Join only records already in this projection. Never follow a user supplied URL."""
    allocations = {
        r["context"]["工作"]: r
        for r in items
        if r["kind"] == "allocation" and "工作" in r["context"]
    }
    flows = {r["id"]: r for r in items if r["kind"] == "flow"}
    variants = {}
    for task in items:
        if task["kind"] == "manuscript":
            variants.setdefault(task["reference"], []).append(task)
    ideas, campaigns = {}, {}
    try:
        ideas = {
            r["id"]: r
            for r in web._read_ideas()
            if not r.get("accountId") or r["accountId"] == account
        }
        with ledger(web.OPERATING_ACCOUNTS.root / "signals.sqlite3", "campaign") as db:
            if db is not None:
                campaigns = {
                    r["id"]: r
                    for r in db.execute("SELECT id,title,idea FROM campaign")
                    if r["idea"] in ideas
                }
    except READ_ERRORS:
        unavailable.append("signal")
    for task in items:
        ctx = task["context"]
        kind = task["kind"]
        if kind == "art":
            linked = [
                v
                for v in variants.get(task["reference"], [])
                if task["target"] == v["target"]
            ]
            if len(linked) == 1:
                task["title"] = linked[0]["title"]
                ctx["稿件版本"] = linked[0]["revision"]
                ctx["出图版本"] = task["revision"]
                task["revision"] = task["revision"].partition("-")[2]
                task["focus"] = "cover"
        if kind in ("flow", "schedule"):
            if kind == "schedule":
                run = flows.get(task["operationId"])
                if (
                    run
                    and not task["legacy"]
                    and run["reference"] == task["reference"]
                    and run["generation"] == task["generation"]
                ):
                    task.update(title=run["title"], aliases=run["aliases"])
            drafts = task.pop("_drafts")
            links = []
            found = []
            for mid in drafts:
                for variant in variants.get(mid, []):
                    if variant["generation"] != task["generation"]:
                        continue
                    found.append(mid)
                    links.append(
                        {
                            "title": variant["title"],
                            "id": variant["id"],
                            "target": variant["target"],
                        }
                    )
            if links:
                task["outputs"] = links
                ctx["原稿"] = "、".join(dict.fromkeys(found))
            if set(drafts) - set(found):
                task["result"] += " · 部分稿件待查回"
                if task["status"] == "done":
                    task["status"] = "unknown"
        if kind == "manuscript":
            run = flows.get(ctx.get("运行"))
            if (
                run
                and run["generation"] == task["generation"]
                and run["reference"] == ctx.get("流程")
            ):
                ctx["流程名称"] = run["title"]
                task["aliases"] = run["aliases"]
                task["origin"] = run["target"]
        work = ctx.get("工作")
        allocation = allocations.get(work)
        if (
            allocation
            and ctx.get("活动", allocation["context"]["活动"])
            == allocation["context"]["活动"]
        ):
            for key in ("活动", "信号", "机会", "分配"):
                ctx.setdefault(key, allocation["context"][key])
            if kind == "run":
                task["target"] = allocation["target"] + "/" + task["id"]
            if kind == "delivery":
                task["target"] = (
                    "#/ideas/campaign/"
                    + ctx["活动"]
                    + "/"
                    + work
                    + "/"
                    + ctx["作品版本"]
                )
        campaign = campaigns.get(ctx.get("活动"))
        if campaign:
            ctx["活动名称"] = campaign["title"]
            ctx.setdefault("选题", campaign["idea"])
            if kind == "allocation":
                task["title"] = campaign["title"]
        idea = ideas.get(ctx.get("选题"))
        if idea:
            ctx["选题名称"] = idea["title"]


READ_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RuntimeError,
    OverflowError,
    sqlite3.Error,
    HTTPException,
    ImportError,
    IndexError,
)


def attach_decisions(web, account, items, sources, unavailable):
    """Surface an opportunity once. Reuse its signal row and the owner's scoped read model."""
    from .marketing_signals import pending_decisions

    sources["decision"] = None
    signals_by_target = {item["target"]: item for item in items if item["kind"] == "signal"}
    try:
        pending = pending_decisions(web.OPERATING_ACCOUNTS, web._read_ideas, account or None)
    except READ_ERRORS:
        unavailable.append("decision")
        return
    for decision in pending:
        if decision["accountId"] and decision["accountId"] != account:
            continue
        link = decision["href"]
        if not re.fullmatch(r"#/ideas/(?:signal|campaign)/[0-9a-f-]{36}", link):
            continue
        target = signals_by_target.get(link)
        # Public opportunities can be opened from the workspace. A named account
        # only sees the ones in its own queue or explicitly assigned to it.
        if account and not target and not decision["accountId"]:
            continue
        action = {"brief": "核对简报", "opportunity": "处理机会", "attribution": "确认归属"}[decision["kind"]]
        if target is None:
            target = row("decision", decision["id"], "", "waiting", "", action, link)
            items.append(target)
        target.update(title=str(decision["title"])[:160], result=decision["reason"][:400],
                      next=action, status="waiting", revision=str(decision["revision"]))
        if target["context"].get("优先处理"):
            target["result"] = "紧急核查 · " + target["result"]
        target["context"][{"brief": "活动", "opportunity": "机会", "attribution": "信号"}[decision["kind"]]] = decision["id"]


def entries(web, account, *, kind="", query="", include_decisions=False):
    """Caller authenticates the selected account before and after this read."""
    sources = COMMON | (ACCOUNT if account else WORKSPACE)
    items, unavailable = [], []
    for name, read in sources.items():
        try:
            items.extend(read(web, account))
        except READ_ERRORS:
            unavailable.append(name)
    if include_decisions:
        attach_decisions(web, account, items, sources, unavailable)
    connect_tasks(web, account, items, unavailable)
    search = query.casefold().strip()
    items = [
        item
        for item in items
        if (not kind or item["kind"] == kind)
        and (not search or any(search in str(v).casefold() for v in item.values()))
    ]
    ranks = {
        "unknown": 0,
        "waiting": 1,
        "failed": 2,
        "running": 3,
        "queued": 4,
        "done": 5,
        "stopped": 6,
    }
    items.sort(key=lambda item: item["at"], reverse=True)
    items.sort(key=lambda item: ranks[item["status"]])
    return {
        "accountId": account,
        "items": items,
        "unavailable": list(dict.fromkeys(unavailable)),
        "sources": list(sources),
    }
