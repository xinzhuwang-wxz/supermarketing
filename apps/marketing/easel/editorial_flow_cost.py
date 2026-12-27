"""Supplementary evidence for one account, binding generation and editorial flow.

Only the budget owner can acknowledge a model response. This journal cannot change admission.
"""

import re

from fastapi import HTTPException

from . import editorial_flow_budget as budget, editorial_flow_usage as usage
from .editorial_flow_runtime import _run_home, home, now, owner
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json
from .recovery_fence import running_writer
from .skills_flow.graph import digest, require


def _path(ctx):
    path = home(ctx) / "costs.json"
    require(
        not any(p.is_symlink() for p in (path, path.parent, path.parent.parent, path.with_suffix(".lock"))),
        "采编账单目录异常",
        409,
    )
    return path


def read(ctx):
    path = _path(ctx)
    existing = path.exists()
    try:
        ledger = read_json(path)
    except HarnessError:
        raise HTTPException(503, "账单记录暂不可读，请核对原记录") from None
    if ledger or existing:
        require(
            ledger.get("owner") == owner(ctx)
            and ledger.get("schema") == 1
            and isinstance(ledger.get("calls"), dict)
            and isinstance(ledger.get("commands"), dict),
            "账单归属或版本异常",
            409,
        )
    return ledger or dict(schema=1, owner=owner(ctx), calls={}, commands={})


def projection(ctx):
    # Unavailable billing evidence must not block schedule pause or original-response lookup.
    try:
        return read(ctx)
    except HTTPException:
        return None


def details(ledger, request, run):
    if ledger is None:
        return dict(usage=None, actualFee=None, billingUnavailable=True)
    row = ledger["calls"].get(request, {})
    require(not row or row["runId"] == run, "账单与原运行不符", 409)
    history = row.get("history", [])
    return dict(
        usage=row.get("usage"),
        observedAt=row.get("observedAt"),
        actualFee=history[-1] if history else None,
        revision=len(history),
    )


def totals(ctx, calls):
    ledger = projection(ctx)
    if ledger is None:
        return dict(actualFee=None, billingUnavailable=True)
    sums = {}
    missing = 0
    for key, call in calls.items():
        bill = details(ledger, key, call["runId"])["actualFee"]
        if bill is None:
            missing += 1
        else:
            currency = bill["currency"]
            sums[currency] = sums.get(currency, 0) + bill["amountMinor"]
    amounts = [dict(currency=k, amountMinor=v, minorUnit=2) for k, v in sorted(sums.items())]
    return dict(
        unbilled=missing, billedAmounts=amounts, actualFee=amounts if amounts and not missing else None
    )


def _context(manager, account, flow):
    require(account, "请先选择经营账号", 403)
    manager.path(account, flow)
    generation = manager.service.account(account)
    catalog = manager.service.catalog(account)
    definition = next((f for f in catalog["flows"] if f["id"] == flow), None)
    require(definition, "找不到当前账号的原工作流", 404)
    ctx = dict(app=manager.web, accountId=account, flowId=flow, bindingGeneration=generation)
    runs = {
        r["id"]: r
        for r in catalog["runs"]
        if r["flowId"] == flow
        and r["accountId"] == account
        and r["bindingGeneration"] == generation
        and not r["trial"]
        and r["source"] in ("ui", "schedule")
    }
    return ctx, definition, runs


def _original(ctx, definition, run, request):
    require(
        run and isinstance(request, str) and re.fullmatch(r"[a-f0-9-]{32,36}", request),
        "找不到原账号、本代次的调用",
        409,
    )
    base = _run_home(dict(ctx, runId=run["id"])) / "model" / request
    scheduled = run["source"] == "schedule"
    try:
        if scheduled:
            call = budget._read(ctx).get("calls", {}).get(request)
            require(call and call["runId"] == run["id"], "原调用与定时轮次不符", 409)
            _, pending = budget.original(ctx, request, include_received=True)
        else:
            version, snapshot = run["version"], run["snapshot"]
            require(
                0 < version <= len(definition["versions"])
                and definition["versions"][version - 1] == snapshot,
                "原工作流版本不符",
                409,
            )
            scope = budget._scope(ctx, snapshot, 0)
            require(scope, "本轮没有豆包采编节点", 409)
            pending = budget.evidence(ctx, request, base, scope, {})
        window = read_json(base.with_suffix(".window"))
        if not scheduled:
            call = dict(
                admittedAt=window.get("admittedAt"),
                receivedAt=window.get("observedAt")
                if window.get("response") and not window.get("rejected")
                else None,
            )
        identity = digest([owner(ctx), run["id"], run["version"], request, pending, window["request"]])
        stage = pending["stage"]
        return pending, dict(
            stage=stage if stage in ("pitch", "write", "review") else None,
            requestId=request,
            runId=run["id"],
            version=run["version"],
            roundId=run["requestId"] if scheduled else None,
            admittedAt=call.get("admittedAt"),
            receivedAt=call.get("receivedAt"),
            identity=identity,
        )
    except (ValueError, KeyError, TypeError, AttributeError, OSError, HarnessError):
        raise HTTPException(409, "原调用或授权凭证不完整，请核对原运行") from None


def listing(manager, account, flow):
    ctx, definition, runs = _context(manager, account, flow)
    ledger = read(ctx)
    calls, unavailable = [], 0
    candidates = {(c["runId"], k) for k, c in budget._read(ctx).get("calls", {}).items()}
    for run in runs.values():
        if run["source"] == "ui" and budget._scope(ctx, run["snapshot"], 0):
            folder = _run_home(dict(ctx, runId=run["id"])) / "model"
            candidates.update((run["id"], p.stem) for p in folder.glob("*.pending"))
    for run_id, request in sorted(candidates):
        try:
            _, row = _original(ctx, definition, runs.get(run_id), request)
            record = ledger["calls"].get(request, {})
            require(not record or record["identity"] == row["identity"], "原凭证已变化", 409)
            calls.append(dict(row, **details(ledger, request, run_id), history=record.get("history", [])))
        except HTTPException as error:
            if error.status_code != 409:
                raise
            unavailable += 1
    require(manager.service.account(account) == ctx["bindingGeneration"], "账号绑定已变化", 409)
    calls.sort(key=lambda c: c["admittedAt"] or "", reverse=True)
    return dict(**owner(ctx), calls=calls, unavailable=unavailable)


def _bill(body, ledger):
    bill = body["bill"]
    require(
        isinstance(bill, dict)
        and set(bill)
        == {"source", "lineId", "currency", "amountMinor", "inputTokens", "outputTokens", "reason"}
        and bill["currency"] in ("CNY", "USD")
        and bill["source"] in ("ark_statement", "ark_export")
        and usage.reference(bill["lineId"])
        and all(usage.count(bill[k]) for k in ("amountMinor", "inputTokens", "outputTokens"))
        and bill["reason"]
        in (("amount", "usage", "reference", "provider") if body["revision"] else ("initial",)),
        "请按方舟账单填写唯一明细编号、原单用量、币种、整数分和更正依据",
    )
    for request, record in ledger["calls"].items():
        require(
            request == body["requestId"] or all(h["lineId"] != bill["lineId"] for h in record["history"]),
            "账单明细已关联其他调用",
            409,
        )
    return dict(
        bill, minorUnit=2, recordedAt=now(), commandId=body["commandId"], revision=body["revision"] + 1
    )


def record(manager, account, flow, body):
    fields = {"action", "bindingGeneration", "requestId", "runId", "identity", "commandId", "revision"}
    require(
        body.get("action") in ("observe", "bill")
        and set(body) == (fields | {"bill", "confirmed"} if body["action"] == "bill" else fields)
        and body.get("confirmed", True) is True
        and usage.reference(body["commandId"])
        and usage.count(body["revision"])
        and usage.count(body["bindingGeneration"])
        and isinstance(body["runId"], str),
        "请核对原调用和账单操作",
    )
    ctx, definition, runs = _context(manager, account, flow)
    require(ctx["bindingGeneration"] == body["bindingGeneration"], "账号绑定已变化", 409)
    request, command = body["requestId"], body["commandId"]
    run = runs.get(body["runId"])
    pending, row = _original(ctx, definition, run, request)
    require(row["identity"] == body["identity"], "原调用凭证已变化", 409)
    fingerprint = digest(body)
    prior = read(ctx)["commands"].get(command)
    observation = usage.observe(pending) if not prior and body["action"] == "observe" else None
    path = _path(ctx)
    with running_writer(manager.root.parent), FileLock(path.with_suffix(".lock")):
        ledger = read(ctx)
        prior = ledger["commands"].get(command)
        require(not prior or prior["digest"] == fingerprint, "该操作编号已用于其他内容", 409)
        require(
            _original(ctx, definition, run, request)[1]["identity"] == row["identity"], "原凭证已变化", 409
        )
        item = ledger["calls"].setdefault(
            request, dict(runId=run["id"], identity=row["identity"], history=[])
        )
        require(item["identity"] == row["identity"], "原调用已变化", 409)
        with manager.web.OPERATING_ACCOUNTS.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(manager.service.account(account) == ctx["bindingGeneration"], "账号绑定已变化", 409)
            if prior:
                return prior["receipt"]
            require(body["revision"] == len(item["history"]), "账单已变化，请刷新后核对", 409)
            if body["action"] == "observe":
                require(
                    observation and item.get("usage", observation) == observation, "原会话用量已变化", 409
                )
                item["usage"] = observation
                item.setdefault("observedAt", now())
            else:
                item["history"].append(_bill(body, ledger))
            receipt = dict(commandId=command, requestId=request, revision=len(item["history"]))
            ledger["commands"][command] = dict(digest=fingerprint, receipt=receipt)
            write_json(path, ledger)
            return receipt
