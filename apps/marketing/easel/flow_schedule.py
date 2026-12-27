"""Durable workflow rounds over DSH inbox receipts, scoped to one flow and binding."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import re
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from . import flow_schedule_dsh as host
from . import flow_schedule_projection as projection
from . import editorial_flow_budget as budget
from .dispatch_authority import readonly
from .file_lock import FileLock
from .harnesses.store import write_json
from .recovery_fence import require_dispatch, running_writer
from .skills_flow import FlowService
from .skills_flow.graph import bounded, digest, ident, require


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def instant(value):
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Missing time zone")
    return date.astimezone(timezone.utc)


def _home(web):
    return web.OPERATING_ACCOUNTS.root / "flow-schedules"


def _read(path):
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        raise HTTPException(503, "调度记录不可读，请检查原目录后重试") from None


def _checks(run):
    """Keep checks tied to the collector, not the editable workflow version."""
    for pin, out in _completed_outputs(run):
        if pin["kind"] != "editorial.collect":
            continue
        cfg = pin["config"]
        scope = (
            pin["version"],
            cfg.get("column"),
            cfg.get("method"),
            cfg.get("profileId") or cfg.get("method"),
            (cfg.get("generationProfile") or {}).get("version"),
        )
        packet = out.get("editorial", {})
        if packet.get("checkedAt"):
            yield (
                scope,
                dict(
                    checkedAt=packet["checkedAt"],
                    sources=packet.get("sources", []),
                    coverage=out.get("coverage", {}),
                ),
            )


def shared_refresh(ctx):
    """Read overlapping rounds from their original checkpoints, including unconfirmed notices."""
    from .editorial_flow_recheck import SourceChanges
    from .skills_flow.service import load

    account, key, generation = ctx["accountId"], ctx["flowId"], ctx["bindingGeneration"]
    data = _read(_home(ctx["app"]) / (digest([account, key]) + ".json"))
    if not data or (data["accountId"], data["flowId"], data["generation"]) != (account, key, generation):
        return None
    with readonly(ctx["app"].OPERATING_ACCOUNTS.root / "skills-flow.sqlite3") as db:
        if not db:
            return None
        current = load(db, account, "run", ctx["runId"])
        if current["source"] != "schedule":
            return None
        row = next((r for r in data["rounds"] if r["id"] == current["requestId"]), None)
        if not row or row["runId"] not in ("", ctx["runId"]) or row["bindingGeneration"] != generation:
            return None
        checks = list(_checks(current))
        changes = SourceChanges(src for _, check in checks for src in check["sources"])
        latest = None
        for other in data["rounds"]:
            later = row["id"] in other["previousRounds"]
            if not later and other["id"] not in row["previousRounds"]:
                continue
            if other["bindingGeneration"] != generation:
                continue
            run_id = other["runId"]
            if not run_id and other["status"] == "queued":
                # The worker may have committed the check before its acknowledgement was lost.
                command = db.execute(
                    "SELECT result FROM commands WHERE account=? AND request=?", (account, other["id"])
                ).fetchone()
                run_id = json.loads(command[0]).get("runId") if command else None
            if not run_id:
                continue
            run = load(db, account, "run", run_id)
            require(
                (run["source"], run["flowId"], run["bindingGeneration"], run["requestId"], run["version"])
                == ("schedule", key, generation, other["id"], other["version"]),
                "查新轮次与运行归属不符",
                409,
            )
            for scope, check in _checks(run):
                if not any(scope == expected for expected, _ in checks):
                    continue
                changes.observe(check["sources"], later=later)
                if later:
                    latest = check
        return changes.result(latest)


def inbox(web, account_id):
    """Read only locally acknowledged rounds; the caller owns active-account admission."""
    result = []
    with readonly(web.OPERATING_ACCOUNTS.root / "skills-flow.sqlite3") as db:
        for path in _home(web).glob("*.json"):
            data = _read(path)
            if data.get("accountId") != account_id:
                continue
            for row in data["rounds"]:
                if (
                    db
                    and "bindingGeneration" in row
                    and "generation" in data
                    and row["bindingGeneration"] == data["generation"]
                    and row["status"] not in ("completed", "cancelled")
                ):
                    found = db.execute(
                        "SELECT body FROM objects WHERE account=? AND kind='run' AND id=?",
                        (account_id, row["runId"]),
                    ).fetchone()
                    if found:
                        run = json.loads(found[0])
                        if (run["source"], run["accountId"], run["requestId"]) != (
                            "schedule",
                            account_id,
                            row["id"],
                        ):
                            raise ValueError("Schedule run mismatch")
                        _settle(data, row, run)
                result.append(row)
    return sorted(result, key=lambda r: r["createdAt"], reverse=True)


def default_config():
    return {
        "timeZone": "Asia/Shanghai",
        "times": ["08:00", "18:00"],
        "sources": [],
        "rules": [],
        "inputs": {},
        "receiver": host.PRESET,
        "enabled": False,
    }


def parse_config(value):
    require(
        isinstance(value, dict) and not value.keys() - {"times", "timeZone", "sources", "inputs"},
        "请核对定时设置",
    )
    result = {**default_config(), **deepcopy(value)}
    try:
        ZoneInfo(result["timeZone"])
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise HTTPException(422, "请填写有效时区，如 Asia/Shanghai") from None
    times = result["times"]
    require(
        isinstance(times, list)
        and 1 <= len(times) <= 8
        and all(isinstance(t, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t) for t in times)
        and len(set(times)) == len(times),
        "请填写 1 至 8 个不同的每日时刻",
    )
    sources = result["sources"]
    require(
        isinstance(sources, list)
        and len(sources) <= 64
        and all(isinstance(s, str) and s.strip() == s and 0 < len(s) <= 128 for s in sources)
        and len(set(sources)) == len(sources),
        "来源名称须唯一，最多 64 项",
    )
    require(isinstance(result["inputs"], dict) and "schedule" not in result["inputs"], "请提供流程输入对象")
    result["times"] = sorted(times)
    result["rules"] = [
        dict(time=t, timeZone=result["timeZone"], marker=uuid4().hex, receiver=host.PRESET)
        for t in result["times"]
    ]
    return result


def _completed_outputs(run):
    for step in run.get("steps", []):
        if step.get("status") != "completed":
            continue
        out = step.get("output", {})
        snapshot = run["snapshot"]
        for part in step["path"].split("/")[:-1]:
            snapshot = snapshot["nodes"][part]["subflow"]
        pin = snapshot["nodes"][step["nodeId"]]
        yield pin, out


def _editorial_outcomes(run):
    """Read only completed delivery receipts, without opening manuscripts or querying notifications."""
    for pin, out in _completed_outputs(run):
        if pin["kind"] != "editorial.deliver" or "manuscript.create" not in pin["permissions"]:
            continue
        if out.get("preview") or out.get("editorial", {}).get("preview"):
            continue
        receipts = out.get("receipts")
        if not isinstance(receipts, list) or not all(
            isinstance(r, dict) and isinstance(r.get("manuscriptId"), str) and r["manuscriptId"]
            for r in receipts
        ):
            continue
        fields = ("manuscriptId", "variantId", "revision", "status", "notification")
        gaps = [
            g if isinstance(g, str) else g.get("reason")
            for g in out.get("gaps", [])
            if isinstance(g, (str, dict))
        ]
        yield dict(
            qualified=out.get("qualified"),
            zeroReason=out.get("zeroReason"),
            gaps=[g for g in gaps if isinstance(g, str) and g],
            receipts=[{k: r[k] for k in fields if k in r} for r in receipts],
        )


def _result(run):
    """Use node receipts, never user-supplied trigger fields, for source and draft accounting."""
    coverage, drafts = {}, {}
    for pin, out in _completed_outputs(run):
        kind = pin["kind"]
        if kind == "editorial.collect":
            coverage.update(out.get("coverage", {}))
        if kind != "subflow" and "manuscript.create" in pin["permissions"]:
            for receipt in out["receipts"] if isinstance(out.get("receipts"), list) else [out]:
                if isinstance(receipt, dict) and isinstance(receipt.get("manuscriptId"), str):
                    drafts[receipt["manuscriptId"]] = bool(receipt.get("reused"))
    return coverage, drafts


def _settle(data, row, run):
    if (
        run["bindingGeneration"] != data["generation"]
        or run["flowId"] != data["flowId"]
        or run["accountId"] != data["accountId"]
        or run["source"] != "schedule"
        or run["requestId"] != row["id"]
        or run["version"] != row["version"]
        or row["runId"] not in ("", run["id"])
    ):
        raise HTTPException(409, "调度与运行归属不符")
    if row["runId"] == run["id"] and row["status"] == run["status"] and run["status"] != "running":
        return
    coverage, drafts = _result(run)
    known = {mid for other in data["rounds"] if other["id"] != row["id"] for mid in other["newIds"]}
    new = [mid for mid, reused in drafts.items() if mid not in known and not reused]
    row.update(
        runId=run["id"],
        version=run["version"],
        status=run["status"],
        error=run.get("error", ""),
        manuscriptIds=list(drafts),
        newIds=new,
        reusedIds=[k for k in drafts if k not in new],
        gaps=[],
        updatedAt=now(),
    )
    windows = row["sourceWindows"]
    for source in windows:
        if coverage.get(source) is True:
            if row["source"] == "dsh" and data["cursors"].get(source, "") < row["through"]:
                data["cursors"][source] = row["through"]
        else:
            row["gaps"].append(source)
    if row["status"] == "completed" and row["source"] == "dsh":
        data["watermark"] = max(row["through"], data.get("watermark", ""))


def _round_view(row, runs):
    """Delivery receipts are display data. Never attach them to the schedule ledger."""
    run = runs.get(row["id"]) if runs else None
    if run and run["id"] == row["runId"] and run["bindingGeneration"] == row["bindingGeneration"]:
        return dict(
            row,
            outcomes=list(_editorial_outcomes(run)),
            startedAt=datetime.fromtimestamp(run["createdAt"], timezone.utc).isoformat(),
        )
    return row


def _due(data, deliveries, at):
    """Coalesce all unclaimed wall-clock slots after the last accepted delivery."""
    config = data["config"]
    zone = ZoneInfo(config["timeZone"])
    rules = {rule["id"]: rule for rule in config["rules"]}
    captured = {
        (d["scheduleId"], instant(d["scheduledAt"]).isoformat(timespec="milliseconds"))
        for r in data["rounds"]
        for d in r["deliveries"]
    }
    pending = {}
    cutoff = instant(at)
    after = instant(config["after"])
    for item in deliveries:
        rule = rules.get(item["scheduleId"])
        stamp = instant(item["scheduledAt"])
        local = stamp.astimezone(zone)
        if (
            not rule
            or not after < stamp <= cutoff
            or local.fold
            or local.strftime("%H:%M:%S.%f") != rule["time"] + ":00.000000"
        ):
            continue
        scheduled = stamp.isoformat(timespec="milliseconds")
        key = (item["scheduleId"], scheduled)
        if key not in captured:
            delivered = instant(item["deliveredAt"])
            if delivered < stamp:
                continue
            if delivered > cutoff:
                # The host crossed the poll cutoff during sync. Include all due receipts next poll.
                return []
            if key not in pending or delivered < instant(pending[key]["deliveredAt"]):
                pending[key] = {**item, "scheduledAt": scheduled}
    # Do not start a partial round while another due rule is still awaiting delivery.
    if any(rule.get("nextAt") and instant(rule["nextAt"]) <= cutoff for rule in rules.values()):
        return []
    return sorted(pending.values(), key=lambda item: item["scheduledAt"])


class FlowSchedules:
    def __init__(self, web, service=None):
        self.web = web
        self.root = _home(web)
        self.service = service or FlowService(web)

    def path(self, account, flow):
        require(ident(flow), "流程编号无效")
        return self.root / (digest([account, flow]) + ".json")

    def _load(self, account, flow, path, *, sync_runs=True):
        catalog = self.service.catalog(account)
        definition = next((f for f in catalog["flows"] if f["id"] == flow), None)
        require(definition, "当前账号下找不到流程", 404)
        data = _read(path) or dict(
            accountId=account,
            flowId=flow,
            revision=0,
            generation=self.service.account(account),
            config=default_config(),
            rounds=[],
            cursors={},
            commands={},
            error="",
            pending="",
        )
        require((data["accountId"], data["flowId"]) == (account, flow), "调度对象不一致", 409)
        runs = {
            r["requestId"]: r
            for r in catalog["runs"]
            if r["source"] == "schedule"
            and r["flowId"] == flow
            and r["bindingGeneration"] == data["generation"]
        }
        if sync_runs:
            for row in data["rounds"]:
                run = runs.get(row["id"])
                if run and row["bindingGeneration"] == data["generation"]:
                    _settle(data, row, run)
        return data, definition, runs

    def view(self, data, definition=None, runs=None):
        config = data["config"]
        ctx = budget.context(self.web, data)
        grant_id = config.get("grantId")
        scope, problem, limit = None, "", 0
        try:
            if definition:
                scope = budget.proposal(ctx, definition)
            if scope:
                limit = budget.ark_limit()
            if config["enabled"] and (scope or grant_id):
                budget.check_round(ctx, grant_id, scope)
        except ValueError as exc:
            problem = str(exc)
        account = data["accountId"]
        current = self.web.OPERATING_ACCOUNTS.get(account) if account else None
        same_binding = (current["bindingGeneration"] if current else self.service.account(account)) == data[
            "generation"
        ]
        queued = data.get("queued", {}).get("requestId")
        rounds = [_round_view(row, runs) for row in reversed(data["rounds"])]
        if same_binding and runs:
            from .editorial_receipts import readers

            reader = readers(self.web)
            lookup = reader.notification
            history = getattr(reader, "notification_history", dict)()
            statuses = {}
            for row in rounds:
                for outcome in row.get("outcomes", []):
                    for receipt in outcome["receipts"]:
                        mid = receipt["manuscriptId"]
                        if mid not in statuses:
                            try:
                                statuses[mid] = lookup(mid)
                            except (OSError, ValueError, TimeoutError):
                                statuses[mid] = "记录不可读"
                        receipt["currentNotification"] = statuses[mid]
                        if mid in history:
                            receipt["notificationHistory"] = history[mid]
        return dict(
            forecast=projection.forecast(data, definition, instant(now())) if same_binding else None,
            charges=projection.charges(ctx, data["rounds"]) if current and same_binding else {},
            queuedRoundId=queued,
            paidScope=scope,
            maxPerRound=limit,
            budget=budget.summary(ctx, grant_id)
            if current and current["bindingGeneration"] == data["generation"]
            else None,
            accountLabel=current["displayName"] if current else "本地工作区",
            flowName=definition["name"] if definition else "",
            activeVersion=definition["activeVersion"] if definition else None,
            bindingChanged=not same_binding,
            flowId=data["flowId"],
            accountId=data["accountId"],
            revision=data["revision"],
            config={k: v for k, v in config.items() if k not in ("session", "rules")},
            rules=[{k: v for k, v in r.items() if k != "marker"} for r in config["rules"]],
            rounds=rounds,
            cursors=data["cursors"],
            pending=data["pending"],
            receiverReady=host.receiver_ready(),
            error=problem or data["error"],
        )

    def get(self, account, flow):
        data, definition, runs = self._load(account, flow, self.path(account, flow))
        return dict(
            self.view(data, definition, runs),
            activeVersion=definition["activeVersion"],
            bindingChanged=data["generation"] != self.service.account(account),
        )

    def _round(self, data, definition, at, key, deliveries, command):
        config = data["config"]
        previous = [
            r
            for r in data["rounds"]
            if r["bindingGeneration"] == data["generation"] and r["status"] in ("running", "failed", "waiting")
        ]
        source_keys = projection.sources(config, definition)
        windows = {
            source: {"from": data["cursors"].get(source, config["startAt"]), "through": at}
            for source in sorted(source_keys)
        }
        row = dict(
            id=key,
            triggerRequestId=command,
            scheduleRevision=data["revision"],
            accountId=data["accountId"],
            flowId=data["flowId"],
            version=definition["activeVersion"],
            bindingGeneration=data["generation"],
            runId="",
            source="dsh" if deliveries else "manual",
            grantId=config.get("grantId") if deliveries else None,
            status="queued",
            error="",
            createdAt=at,
            updatedAt=at,
            timeZone=config["timeZone"],
            sourceWindows=windows,
            through=at,
            deliveries=deliveries,
            previousRounds=[r["id"] for r in previous],
            newIds=[],
            reusedIds=[],
            manuscriptIds=[],
            gaps=list(windows),
        )
        row["from"] = min(
            (w["from"] for w in windows.values()), default=data.get("watermark", config["startAt"])
        )
        inputs = deepcopy(config["inputs"])
        inputs["schedule"] = {
            "roundId": key,
            "from": row["from"],
            "through": at,
            "sourceWindows": windows,
            "previousRounds": [{k: r[k] for k in ("id", "runId", "status")} for r in previous],
            "knownManuscriptIds": list(
                dict.fromkeys(
                    mid
                    for r in data["rounds"]
                    if r["bindingGeneration"] == data["generation"]
                    for mid in r["manuscriptIds"]
                )
            ),
        }
        data["rounds"].append(row)
        data["queued"] = dict(
            action="run", flowId=data["flowId"], revision=definition["revision"], requestId=key, inputs=inputs
        )
        return row

    def _launch(self, data, persist, *, defer_commit=False):
        request = data["queued"]
        row = next(r for r in data["rounds"] if r["id"] == request["requestId"])
        if not row["runId"]:
            try:
                require(
                    row["bindingGeneration"] == self.service.account(data["accountId"]),
                    "原账号绑定已变化，请核对后重新开轮",
                    409,
                )
                result = self.service.execute(data["accountId"], request, source="schedule")
                _settle(data, row, result["run"])
            except HTTPException as exc:
                if exc.status_code >= 500 or exc.status_code == 408:
                    row.update(error="开轮结果待核对，请查回原轮", updatedAt=now())
                    persist()
                    raise
                row.update(status="failed", error=str(exc.detail), updatedAt=now())
        data.pop("queued")
        if not defer_commit:
            persist()

    def _resume_queued(self, data, definition, persist, *, defer_commit=False):
        queued = data["queued"]
        row = next(r for r in data["rounds"] if r["id"] == queued["requestId"])
        if not row["runId"]:
            require_dispatch(self.root.parent)
            require(
                not data["pending"]
                and data["generation"] == self.service.account(data["accountId"])
                and row["bindingGeneration"] == data["generation"]
                and row["version"] == definition["activeVersion"]
                and queued["revision"] == definition["revision"]
                and row.get("scheduleRevision", data["revision"]) == data["revision"],
                "原调度、账号或工作流已变化，请核查并结束未启动的原轮",
                409,
            )
            ctx = budget.context(self.web, data)
            scope = budget.proposal(ctx, definition)
            if row["source"] == "dsh":
                require(
                    data["config"]["enabled"] and row.get("grantId") == data["config"].get("grantId"),
                    "原定时或授权已暂停，请核对原轮",
                    409,
                )
                if scope or row.get("grantId"):
                    budget.check_round(ctx, row.get("grantId"), scope)
            else:
                require(not scope, "手动调度不允许付费采编", 403)
        self._launch(data, persist, defer_commit=defer_commit)

    def command(self, account, flow, body, *, background=False):
        bounded(body, 256_000)
        try:
            return self._change(account, flow, body, background)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    def _change(self, account, flow, body, background):
        action, request = body.get("action"), body.get("requestId")
        recovery = action in ("settle", "continue", "dismiss")
        require(
            recovery or action in ("save", "enable", "pause", "manual", "poll", "reconcile"), "调度操作无效"
        )
        require(isinstance(request, str) and re.fullmatch(r"[\w.:-]{1,128}", request), "请提供请求编号")
        require(
            not body.keys()
            - {"requestId", "action", "revision", "version", "confirmed"}
            - (
                {"roundId"}
                if recovery
                else {"modelRequestId"}
                if action == "reconcile"
                else {"config", "arkBudget"}
            ),
            "未知调度参数",
        )
        path = self.path(account, flow)
        if action == "pause" and body.get("confirmed") is True:
            # The flow lock covers the whole run. Revocation cannot wait behind a provider response.
            with running_writer(self.root.parent):
                live = _read(path)
                if (
                    live
                    and live.get("accountId") == account
                    and live.get("flowId") == flow
                    and type(body.get("revision")) is int
                    and live["revision"] == body["revision"]
                    and request not in live["commands"]
                ):
                    budget.revoke(budget.context(self.web, live), live["config"].get("grantId"))
        with running_writer(self.root.parent), FileLock(path.with_suffix(".lock")):
            prior = _read(path)
            if action == "pause":
                require(
                    prior and prior["accountId"] == account and prior["flowId"] == flow, "找不到此调度", 404
                )
                data, definition, runs = deepcopy(prior), None, None
            else:
                data, definition, runs = self._load(account, flow, path, sync_runs=action != "reconcile")
            config = data["config"]
            ctx = budget.context(self.web, data)

            def persist():
                nonlocal prior
                if data != prior:
                    write_json(path, data)
                    prior = deepcopy(data)

            if request in data["commands"]:
                require(data["commands"][request] == digest(body), "此调度请求编号已被使用", 409)
                if data.get("queued") and action in ("manual", "poll"):
                    pending = next(r for r in data["rounds"] if r["id"] == data["queued"]["requestId"])
                    if pending.get("triggerRequestId") == request or (
                        action == "manual" and pending["id"] == "manual-" + digest([account, flow, request])
                    ):
                        self._resume_queued(data, definition, persist)
                return self.view(data, definition, runs if action == "reconcile" else None)
            if not background:
                require(
                    type(body.get("revision")) is int and body["revision"] == data["revision"],
                    "调度设置已更新，请刷新后重试",
                    409,
                )
            if recovery:
                queued = data.get("queued")
                require(
                    queued and body.get("roundId") == queued["requestId"] and body.get("confirmed") is True,
                    "待核对轮次已变化，请先刷新",
                    409,
                )
                row = next(r for r in data["rounds"] if r["id"] == queued["requestId"])
                if row["runId"]:
                    # The business transaction committed before the schedule receipt. Never drive it twice.
                    action = "settle"
                    data.pop("queued")
                elif action == "dismiss":
                    row.update(status="cancelled", updatedAt=now(), error="人工结束未启动的原轮")
                    data.pop("queued")
                else:
                    require(action == "continue", "尚未查到原运行，未再次递交", 409)
                    require(type(body.get("version")) is int and body["version"] == row["version"],
                            "工作流版本已变化，请核对待处理的原轮", 409)
                    self._resume_queued(data, definition, persist, defer_commit=True)
                row["recovery"] = {"action": action, "at": now(), "requestId": request}
                data["commands"][request] = digest(body)
                data["error"] = ""
                persist()
                return self.view(data, definition, runs)
            if action == "reconcile":

                def guard():
                    require(
                        account and data["generation"] == self.service.account(account), "原账号绑定已变化", 409
                    )

                budget.reconcile(ctx, body.get("modelRequestId"), guard)
                data["commands"][request] = digest(body)
                persist()
                return self.view(data, definition, runs)
            at = now()
            if action != "pause":
                require_dispatch(self.root.parent)
                require(not data["pending"] or data["pending"] == action, "请先核对未完成的调度变更", 409)
                require(definition["activeVersion"], "请先启用工作流版本", 409)
                if not background:
                    require(
                        type(body.get("version")) is int and body["version"] == definition["activeVersion"],
                        "流程版本已变化，请刷新",
                        409,
                    )
                if action != "save":
                    require(
                        data["generation"] == self.service.account(account),
                        "账号绑定已变化，请重新保存设置",
                        409,
                    )
                if data.get("queued"):
                    pending = next(r for r in data["rounds"] if r["id"] == data["queued"]["requestId"])
                    if pending["runId"]:
                        data.pop("queued")
                        persist()
                    elif action == "poll" and pending["source"] == "dsh":
                        self._resume_queued(data, definition, persist)
                    else:
                        raise HTTPException(409, "原轮尚未启动，请先核对该轮，未创建新运行")
            if action == "save":
                require(not config["enabled"], "调整时刻前请先暂停", 409)
                config = parse_config(body.get("config"))
                generation = self.service.account(account)
                if generation != data["generation"]:
                    data.pop("refresh", None)
                    data.pop("watermark", None)
                    data["cursors"] = {}
                data.update(config=config, generation=generation)
                config["startAt"] = at
            elif action in ("pause", "enable"):
                require(body.get("confirmed") is True and config["rules"], "请保存并确认调度变更")
                require(action == "pause" or not config["enabled"], "定时已启用", 409)
                if action == "pause":
                    require(config["enabled"] or data["pending"], "定时未启用", 409)
                    budget.revoke(ctx, config.get("grantId"))
                else:
                    require(
                        config.get("receiver") == host.PRESET and host.receiver_ready(),
                        "请启动带专用收件箱的 DSH 并重新保存设置",
                        409,
                    )
                    scope = budget.proposal(ctx, definition)
                    if scope:
                        config["grantId"] = budget.issue(ctx, scope, body.get("arkBudget"), request)
                    else:
                        require("arkBudget" not in body, "当前流程没有豆包采编动作，请刷新后再启用", 409)
                        config.pop("grantId", None)
                data.update(pending=action, error="")
                config["enabled"] = False
                persist()
                try:
                    host.sync(data, action, persist)
                except HTTPException as exc:
                    if not config.get("session") and not any(rule.get("id") for rule in config["rules"]):
                        data["pending"] = ""
                    data["error"] = str(exc.detail)
                    persist()
                    raise
                config.update(enabled=action == "enable", after=at)
                data["pending"] = ""
                if action == "pause":
                    definition = next(
                        (f for f in self.service.catalog(account)["flows"] if f["id"] == flow), None
                    )
            elif action == "manual":
                require(body.get("confirmed") is True and config["rules"], "请先保存并确认手动开轮", 409)
                require(
                    not budget.proposal(ctx, definition),
                    "豆包采编手动开轮请从「运行」单独确认，本页授权只用于正式定时",
                    403,
                )
                self._round(data, definition, at, "manual-" + digest([account, flow, request]), [], request)
            else:
                require(config["enabled"], "当前调度已暂停", 409)
                scope = budget.proposal(ctx, definition)
                if scope or config.get("grantId"):
                    budget.check_round(ctx, config.get("grantId"), scope)
                deliveries = _due(data, host.sync(data, "poll", persist), at)
                if deliveries:
                    key = "timer-" + digest([[d["scheduleId"], d["scheduledAt"]] for d in deliveries])
                    self._round(data, definition, at, key, deliveries, request)
            if action in ("save", "enable", "pause"):
                data["revision"] += 1
            if not background:
                data["commands"][request] = digest(body)
            data["error"] = ""
            persist()
            if data.get("queued"):
                self._launch(data, persist)
            return self.view(data, definition)

    def tick(self):
        if not self.root.is_dir():
            return
        for path in self.root.glob("*.json"):
            try:
                data = _read(path)
                if data.get("config", {}).get("enabled") and path == self.path(
                    data["accountId"], data["flowId"]
                ):
                    self.command(
                        data["accountId"],
                        data["flowId"],
                        dict(action="poll", requestId=uuid4().hex),
                        background=True,
                    )
            except (HTTPException, OSError, KeyError, ValueError):
                try:
                    with running_writer(self.root.parent), FileLock(path.with_suffix(".lock")):
                        saved = _read(path)
                        if saved.get("config", {}).get("enabled") and not saved.get("error"):
                            saved["error"] = "本轮未确认，请核对调度、账号权限和 DSH 连接"
                            write_json(path, saved)
                except (HTTPException, OSError):
                    # An unavailable ledger must not starve other independent workflows.
                    continue
