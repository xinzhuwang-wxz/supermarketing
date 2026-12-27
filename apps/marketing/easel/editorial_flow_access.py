"""Local human-only grants for an already imported archive and verified loopback model."""

import asyncio
import re

import httpx

from .editorial_archive import EditorialArchive
from .editorial_flow_runtime import (
    ARK_MODEL,
    ark_limit,
    model_endpoint,
    approved_route,
    digest,
    home,
    owner,
    policy,
)
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.dsh_model_config import OLLAMA_LOCAL_URL
from .harnesses.store import write_json
from .recovery_fence import running_writer
from .runtime_control import discover_connection, RuntimeControlError
from .skills_flow.graph import require
from .skills_flow.service import load


def local_model(row):
    """Reject Ollama aliases backed by remote hosts even on a loopback transport."""
    if row["baseUrl"].rstrip("/") != OLLAMA_LOCAL_URL:
        raise ValueError("本机 Ollama 端口发生变化，请重新确认")
    base = row["baseUrl"].rstrip("/").removesuffix("/v1")
    model = row["model"]
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]+", model) or "cloud" in model.lower():
        raise ValueError("仅允许本机已安装的模型")
    with httpx.Client(base_url=base, timeout=5, follow_redirects=False, trust_env=False) as client:
        data = client.post("/api/show", json={"model": model}).raise_for_status().json()
        if data.get("remote_host") or data.get("remote_model") or not data.get("model_info"):
            raise ValueError("请改用已安装的本机模型")
        running = client.get("/api/ps").raise_for_status().json()["models"]
        return next((m["context_length"] for m in running if m.get("model") == model), 0)


def models():
    from .harnesses.dsh_model_config import read_chat_config

    try:
        live = discover_connection()
        env = {"SUPERMARKETING_DSH_URL": live["dsh_url"], "SUPERMARKETING_DSH_TOKEN": live["dsh_token"]}
        data = asyncio.run(read_chat_config(env))
    except (HarnessError, OSError, RuntimeControlError, KeyError, httpx.HTTPError):
        return []
    choices = []
    for row in data["rows"]:
        route = "supermarketing-" + row["name"] + "/" + row["model"]
        try:
            approved_route(route, data)
            if route != ARK_MODEL:
                local_model(row)
            choices.append(route)
        except (ValueError, OSError, KeyError, TypeError, httpx.HTTPError):
            continue
    return sorted(choices, key=lambda item: item != ARK_MODEL)


def _ctx(service, account, flow):
    require(account, "请先选择经营账号", 403)
    generation = service.account(account)
    with service.db() as db:
        record = load(db, account, "flow", flow)
    require(any(n["kind"] == "editorial.collect" for n in record["draft"]["nodes"]), "请先保存采编工作流")
    return dict(app=service.app, flowId=flow, accountId=account, bindingGeneration=generation)


def _archive(service, ctx):
    scope = (ctx["flowId"], ctx["accountId"])

    def current():
        return scope if service.account(scope[1]) == ctx["bindingGeneration"] else None

    return EditorialArchive(service.root / "editorial-archive", scope, current)


def _snapshots(service, ctx):
    archive = _archive(service, ctx)
    try:
        summary = archive.summary()
        return [
            dict(
                id=summary["snapshot"],
                profileId=summary["profileId"],
                preferenceRevision=len(archive.history()),
                skills=summary["skills"],
            )
        ]
    except LookupError:
        return []


def _view(access):
    active = None
    if (
        access.get("models")
        and access.get("snapshots")
        and access.get("endpoint") == model_endpoint(access["models"][0])
    ):
        active = dict(model=access["models"][0], snapshot=access["snapshots"][0])
    return dict(revision=access.get("revision", 0), active=active)


def catalog(service, account, flow):
    ctx = _ctx(service, account, flow)
    snapshots = _snapshots(service, ctx)
    choices = models() if snapshots else []
    require(service.account(account) == ctx["bindingGeneration"], "账号绑定已变化", 403)
    return dict(
        accountId=account,
        flowId=flow,
        generation=ctx["bindingGeneration"],
        snapshots=snapshots,
        models=choices,
        arkModel=ARK_MODEL or "",
        arkLimit=ark_limit(),
        **_view(policy(ctx)),
    )


def command(service, account, body):
    ctx = _ctx(service, account, body.get("flowId"))
    action = body.get("action")
    require(action in ("enable", "revoke", "import"), "请指定授权操作")
    required = {"action", "flowId", "requestId", "revision"}
    if action == "import":
        required.update({"profileId", "expectedSnapshot"})
        require(
            isinstance(body.get("profileId"), str)
            and (body.get("expectedSnapshot") is None or isinstance(body.get("expectedSnapshot"), str)),
            "请核对插件和当前版本",
        )
    if action == "enable":
        required.update({"snapshot", "model"})
        if ARK_MODEL and body.get("model") == ARK_MODEL:
            require(body.get("arkConfirmed") is True, "使用豆包前请确认对外发送的材料和计费范围", 403)
            required.add("arkConfirmed")
    require(
        set(body) == required
        and type(body["revision"]) is int
        and isinstance(body["requestId"], str)
        and re.fullmatch(r"[\w.:-]{1,160}", body["requestId"]),
        "授权请求字段无效",
    )
    path = home(ctx) / "access.json"
    with running_writer(service.root), FileLock(path.with_suffix(".lock")):
        data = policy(ctx)
        requests = data.setdefault("requests", {})
        old = requests.get(body["requestId"])
        if old:
            require(old["digest"] == digest(body), "相同授权操作编号已用于其他内容", 409)
            return _view(data)
        require(body["revision"] == data.get("revision", 0), "授权版本已变化，请刷新", 409)
        if action == "import":
            require(service.accounts.get(account)["platform"] == "wechat-oa", "请先选择对应平台的账号", 403)
            try:
                _archive(service, ctx).import_profile(
                    body["profileId"], expected_snapshot=body["expectedSnapshot"]
                )
            except ValueError as exc:
                require(False, str(exc), 409)
        if action == "enable":
            require(
                any(x["id"] == body["snapshot"] for x in _snapshots(service, ctx)), "未导入本流程归档", 403
            )
            require(body["model"] in models(), "模型未通过宿主授权与路由核验", 403)
        data.update(
            owner=owner(ctx),
            endpoint=model_endpoint(body["model"]) if action == "enable" else "",
            arkConfirmed=action == "enable"
            and body["model"] == ARK_MODEL
            and body.get("arkConfirmed") is True,
            revision=body["revision"] + 1,
            snapshots=[body["snapshot"]] if action == "enable" else [],
            models=[body["model"]] if action == "enable" else [],
        )
        requests[body["requestId"]] = dict(digest=digest(body), revision=data["revision"])
        require(service.account(account) == ctx["bindingGeneration"], "账号绑定已变化", 403)
        write_json(path, data)
        return _view(data)
