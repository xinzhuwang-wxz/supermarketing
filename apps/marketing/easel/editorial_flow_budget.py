"""Operator-authorized count budgets for scheduled editorial requests. Never supply provider credentials."""

from datetime import datetime, timezone
import json
import os
import re

from .dispatch_authority import readonly
from .editorial_flow_runtime import (
    ARK_ENDPOINT,
    ARK_MODEL,
    _run_home,
    ark_limit,
    home,
    owner,
    policy,
    require,
)
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json
from .recovery_fence import require_dispatch
from .skills_flow.graph import digest


def _path(ctx):
    return home(ctx) / "schedule-budget.json"


def _read(ctx):
    path = _path(ctx)
    require(not path.is_symlink(), "定时授权目录异常，请核对本地记录")
    return read_json(path)


def _time():
    return datetime.now(timezone.utc)


def _deadline(value):
    require(isinstance(value, str), "请填写授权截止时间")
    try:
        deadline = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("授权截止时间无效") from None
    require(deadline.tzinfo is not None and deadline > _time(), "定时授权已到期或缺少时区")
    return deadline.isoformat()


def context(web, data):
    return dict(
        app=web, accountId=data["accountId"], flowId=data["flowId"], bindingGeneration=data["generation"]
    )


def proposal(ctx, definition):
    """Only direct editorial nodes may use this flow's grant. Nested scopes need their own authority."""
    version = definition["activeVersion"]
    if not version:
        return None
    return _scope(ctx, definition["versions"][version - 1])


def _scope(ctx, snapshot, revision=None):
    archives = set()
    nested = False

    def visit(graph):
        nonlocal nested
        for node in graph["nodes"].values():
            if "subflow" in node:
                visit(node["subflow"])
            if ARK_MODEL and node["kind"] == "editorial.collect" and node["config"].get("model") == ARK_MODEL:
                archives.add(node["config"].get("snapshot", ""))
                nested |= graph is not snapshot

    visit(snapshot)
    if not archives:
        return None
    return dict(
        **owner(ctx),
        version=snapshot["version"],
        workspace=digest(str(ctx["app"].OPERATING_ACCOUNTS.root.resolve())),
        flowDigest=snapshot["digest"],
        model=ARK_MODEL,
        snapshots=sorted(archives),
        nested=nested,
        grantRevision=policy(ctx).get("revision", 0) if revision is None else revision,
    )


def _check_scope(ctx, scope, *, preview=False):
    require(
        ctx.get("accountId") and scope and all(scope.get(k) == v for k, v in owner(ctx).items()),
        "定时授权的原账号、绑定代次或工作流不符",
    )
    require(not scope["nested"], "子流程中的豆包调用需独立授权，请直接启用采编流程的调度")
    require_dispatch(ctx["app"].OPERATING_ACCOUNTS.root)
    access = policy(ctx)
    require(
        access.get("arkConfirmed") is True
        and scope["model"] == ARK_MODEL
        and access.get("revision") == scope["grantRevision"]
        and access.get("endpoint") == ARK_ENDPOINT
        and ARK_MODEL in access.get("models", ())
        and all(s in access.get("snapshots", ()) for s in scope["snapshots"])
        and (preview or os.getenv("SUPERMARKETING_EDITORIAL_ARK_MODEL") == ARK_MODEL),
        "豆包路由、采编授权或归档已变化，请重新核对",
    )


def issue(ctx, scope, args, request_id):
    require(
        isinstance(args, dict)
        and set(args) == {"scope", "perRound", "total", "expiresAt", "confirmed"}
        and args["confirmed"] is True
        and digest(scope) == digest(args["scope"]),
        "请单独确认本版豆包定时授权、请求次数和截止时间。金额上限缺少可靠报价时无法启用",
    )
    limit, total = args["perRound"], args["total"]
    require(
        type(limit) is int and type(total) is int and 1 <= limit <= min(total, ark_limit()),
        "请核对每轮上限、累计上限与宿主允许次数",
    )
    grant_id = digest([scope, request_id])
    grant = dict(scope=scope, perRound=limit, total=total, expiresAt=_deadline(args["expiresAt"]))
    path = _path(ctx)
    with FileLock(path.with_suffix(".lock")):
        _check_scope(ctx, scope)
        data = _read(ctx)
        grants = data.setdefault("grants", {})
        if grant_id in grants:
            require(
                all(grants[grant_id].get(k) == v for k, v in grant.items())
                and data.get("active") == grant_id,
                "此授权请求已变更或撤销，请核对原操作",
            )
            return grant_id
        require(
            not any(not c.get("receivedAt") for c in data.get("calls", {}).values()),
            "原定时请求结果未知，请先查回原请求",
        )
        grants[grant_id] = dict(grant, requestId=request_id, grantedAt=_time().isoformat())
        data["active"] = grant_id
        write_json(path, data)
    return grant_id


def revoke(ctx, grant_id):
    if not grant_id:
        return
    path = _path(ctx)
    with FileLock(path.with_suffix(".lock")):
        data = _read(ctx)
        if data.get("active") == grant_id:
            data["grants"][grant_id]["revokedAt"] = _time().isoformat()
            data["active"] = ""
            write_json(path, data)


def _active(ctx, data, grant_id, scope, *, preview=False):
    require(grant_id and data.get("active") == grant_id, "本轮没有有效定时授权，或定时授权已撤销")
    grant = data["grants"][grant_id]
    require(grant["scope"] == scope, "当前工作流版本或模型授权已变化，请重新授权定时")
    _deadline(grant["expiresAt"])
    _check_scope(ctx, scope, preview=preview)
    return grant


def check_round(ctx, grant_id, scope):
    data = _read(ctx)
    grant = _active(ctx, data, grant_id, scope)
    calls = list(data.get("calls", {}).values())
    require(not any(not c.get("receivedAt") for c in calls), "原定时请求回执未知，请在调度中查回原请求")
    require(
        sum(c["grantId"] == grant_id for c in calls) < grant["total"] and ark_limit() > 0,
        "定时累计额度已用完或宿主已停用豆包请求",
    )


def summary(ctx, grant_id):
    data = _read(ctx)
    calls = data.get("calls", {})
    pending = next((key for key, call in calls.items() if not call.get("receivedAt")), None)
    if pending:
        grant_id = calls[pending]["grantId"]
    grant = data.get("grants", {}).get(grant_id)
    if not grant:
        return None
    from .editorial_flow_cost import totals

    selected = {key: c for key, c in calls.items() if c["grantId"] == grant_id}
    calls = selected.values()
    return dict(
        **grant,
        active=data.get("active") == grant_id,
        used=len(calls),
        pending=sum(not c.get("receivedAt") for c in calls),
        pendingRequestId=pending,
        **totals(ctx, selected),
    )


def _origin(ctx):
    root = ctx["app"].OPERATING_ACCOUNTS.root
    with readonly(root / "skills-flow.sqlite3") as db:
        require(db is not None, "无法核对原调度")

        def get(kind, ident):
            row = db.execute(
                "SELECT body FROM objects WHERE account=? AND kind=? AND id=?",
                (ctx["accountId"], kind, ident),
            ).fetchone()
            require(row, "找不到原调度工作流或运行")
            return json.loads(row[0])

        flow = get("flow", ctx["flowId"])
        run = get("run", ctx["runId"])
    snapshot = run["snapshot"]
    version = run["version"]
    require(
        run["source"] == "schedule"
        and run["trial"] is False
        and run["id"] == ctx["runId"]
        and run["accountId"] == ctx["accountId"]
        and run["flowId"] == ctx["flowId"] == snapshot["flowId"]
        and run["bindingGeneration"] == ctx["bindingGeneration"]
        and 0 < version <= len(flow["versions"])
        and version == snapshot["version"]
        and flow["versions"][version - 1] == snapshot
        and snapshot["digest"] == digest({k: v for k, v in snapshot.items() if k != "digest"}),
        "无法核对原调度运行与流程快照",
    )
    schedule = read_json(root / "flow-schedules" / (digest([ctx["accountId"], ctx["flowId"]]) + ".json"))
    row = next((r for r in schedule.get("rounds", ()) if r["id"] == run["requestId"]), None)
    require(
        row
        and schedule["accountId"] == row["accountId"] == ctx["accountId"]
        and schedule["flowId"] == row["flowId"] == ctx["flowId"]
        and schedule["generation"] == ctx["bindingGeneration"]
        and row["source"] == "dsh"
        and row["deliveries"]
        and row.get("grantId")
        and row["bindingGeneration"] == ctx["bindingGeneration"]
        and row["version"] == version
        and row["runId"] in ("", ctx["runId"]),
        "本轮不属于已确认的定时投递",
    )
    return flow, snapshot, schedule, row["grantId"]


def _run(ctx, config, data, *, preview=False):
    require(
        ctx["source"] == "schedule" and not ctx["trial"] and config["model"] == ARK_MODEL,
        "此授权只用于定时采编",
    )
    flow, snapshot, schedule, grant_id = _origin(ctx)
    scope = proposal(ctx, flow)
    require(
        scope
        and scope["version"] == ctx["version"] == snapshot["version"]
        and config["snapshot"] in scope["snapshots"],
        "当前运行与定时授权版本不符",
    )
    require(
        schedule["config"]["enabled"] and grant_id == schedule["config"].get("grantId"), "本轮定时授权已停止"
    )
    return grant_id, _active(ctx, data, grant_id, scope, preview=preview)


def verify_returned_scope(ctx, config):
    """Verify the original live schedule and its grant without admitting a request."""
    _run(ctx, config, _read(ctx), preview=True)


def authorize(ctx, config):
    """Running editorial stages requires current authority, even when replaying a prior stage."""
    _, grant = _run(ctx, config, _read(ctx))
    return min(ark_limit(), grant["perRound"])


def _identity(snapshot, native, request):
    return digest([snapshot, native["native_id"], native["after_seq"], request])


def admit(ctx, config, request_id, *, native=None, request=None):
    """Reserve a logical request once, before handing it to the local DSH adapter."""
    path = _path(ctx)
    with FileLock(path.with_suffix(".lock")):
        data = _read(ctx)
        grant_id, grant = _run(ctx, config, data)
        calls = data.setdefault("calls", {})
        require(request_id not in calls, "该豆包请求已经登记，请查回原结果")
        require(not any(not c.get("receivedAt") for c in calls.values()), "原豆包请求尚未确认，已暂停新调用")
        used = [c for c in calls.values() if c["grantId"] == grant_id]
        require(len(used) < grant["total"], "本次定时授权累计调用次数已用完")
        require(
            sum(c["runId"] == ctx["runId"] for c in used) < min(ark_limit(), grant["perRound"]),
            "本轮豆包调用次数已用完",
        )
        call = dict(grantId=grant_id, runId=ctx["runId"], admittedAt=_time().isoformat())
        if native is not None or request is not None:
            require(
                native and request and native.get("request_id") == request.get("requestId") == request_id,
                "原采编请求编号不符",
            )
            call["identityDigest"] = _identity(config["snapshot"], native, request)
        calls[request_id] = call
        write_json(path, data)


def settle(ctx, request_id):
    """Mark a confirmed reply; actual Ark billing remains unknown."""
    path = _path(ctx)
    with FileLock(path.with_suffix(".lock")):
        data = _read(ctx)
        call = data.get("calls", {}).get(request_id)
        require(call and call["runId"] == ctx["runId"], "找不到本轮原请求记录")
        if not call.get("receivedAt"):
            call["receivedAt"] = _time().isoformat()
            write_json(path, data)


def _restored_response(ctx, request_id, grant_id, grant, call, base):
    """The original workspace may be used solely to account for this archived request."""
    from .recovery import restored_json_evidence

    try:
        paths = [_path(ctx), *(base.with_suffix(ext) for ext in (".pending", ".inputs", ".window"))]
        sources, (ledger, *evidence) = restored_json_evidence(ctx["app"].OPERATING_ACCOUNTS.root, paths)
        original = ledger["calls"][request_id]
        require(
            grant["scope"]["workspace"] in {digest(path) for path in sources}
            and ledger["grants"][grant_id] == grant
            and (original == call or original == {k: v for k, v in call.items() if k != "receivedAt"}),
            "原定时请求与恢复切点不符",
        )
        return evidence
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError("原定时请求与恢复切点不符，请核对独立归档") from error


def reconcile(ctx, request_id, guard):
    """Confirm only the original scheduled response. Do not resume its workflow or adopt its output."""
    from .flow_schedule_dsh import confirm_response

    require(isinstance(request_id, str) and re.fullmatch(r"[a-f0-9-]{32,36}", request_id), "请核对原请求编号")
    guard()
    ctx, pending = original(ctx, request_id)
    if pending is None:
        return
    confirm_response(pending["native_id"], request_id, pending["after_seq"])
    guard()
    settle(ctx, request_id)


def original(ctx, request_id, *, include_received=False):
    ledger = _read(ctx)
    call = ledger.get("calls", {}).get(request_id)
    require(call, "没有找到本账号的原定时请求")
    ctx = dict(ctx, runId=call["runId"])
    _, snapshot, _, grant_id = _origin(ctx)
    grant = ledger["grants"].get(grant_id)
    require(grant and grant_id == call["grantId"], "原请求与投递授权不符")
    scope = grant["scope"]
    expected = _scope(ctx, snapshot, scope["grantRevision"])
    base = _run_home(ctx) / "model" / request_id
    archived = None
    if expected and scope.get("workspace") != expected["workspace"]:
        archived = _restored_response(ctx, request_id, grant_id, grant, call, base)
        expected["workspace"] = scope["workspace"]
    require(
        scope == expected and not scope["nested"] and grant_id == digest([scope, grant["requestId"]]),
        "已投递请求与原授权版本不符",
    )
    if call.get("receivedAt") and not include_received:
        return ctx, None
    return ctx, evidence(ctx, request_id, base, scope, call, archived)


def evidence(ctx, request_id, base, scope, call, archived=None):
    def read_part(suffix):
        path = base.with_suffix(suffix)
        require(
            not path.is_symlink() and path.resolve().is_relative_to(home(ctx).resolve()), "原请求记录目录异常"
        )
        try:
            return read_json(path)
        except HarnessError:
            raise ValueError("原请求记录不可读，请核对原记录") from None

    pending = read_part(".pending")
    trace = read_part(".inputs")
    window = read_part(".window")
    require(archived is None or archived == [pending, trace, window], "原定时请求凭证与恢复切点不符")
    request = window.get("request", {})
    require(
        isinstance(request, dict)
        and pending.get("request_id") == trace.get("requestId") == request.get("requestId") == request_id
        and trace.get("snapshot") in scope["snapshots"]
        and trace.get("model") == request.get("model") == ARK_MODEL
        and trace.get("endpoint") == request.get("endpoint") == ARK_ENDPOINT
        and pending.get("prompt")
        and pending["prompt"] == trace.get("prompt") == request.get("prompt")
        and pending.get("stage")
        and pending["stage"] == trace.get("phase") == request.get("stage")
        and isinstance(pending.get("native_id"), str)
        and pending["native_id"]
        and type(pending.get("after_seq")) is int
        and pending["after_seq"] >= 0,
        "原定时请求凭证缺失或不一致，请核对原记录",
    )
    if "identityDigest" in call:
        require(
            _identity(trace["snapshot"], pending, request) == call["identityDigest"],
            "原请求会话或提交凭证已变化，请核对原记录",
        )
    return pending
