"""Read and edit the provider selection used by the running DSH."""

import asyncio
import re
from typing import Mapping

from .base import HarnessError
from .dsh import _Peer
from .dsh_model_config import DSHModelConfigError, _rpc


_CAPABILITIES = ("search", "fetch")
_SOURCES = ("configuration", "environment", "automatic")
_STATES = ("selected", "missing", "unavailable", "ambiguous", "error")
_BILLING = ("auto", "account", "api-key")
_PROVIDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_PROVIDER_FIELDS = {"search": "searchProvider", "fetch": "fetchProvider"}


def _billing_settings(description):
    if not isinstance(description, dict) or not isinstance(description.get("namespaces"), list):
        return {}
    for namespace in description["namespaces"]:
        if isinstance(namespace, dict) and namespace.get("ns") == "web-deepseek-api":
            value = namespace.get("value")
            return value if isinstance(value, dict) else {}
    return {}


def _capability(kind, row, billing):
    if not isinstance(row, dict) or row.get("state") not in _STATES or row.get("source") not in _SOURCES:
        raise ValueError("invalid DSH provider status")
    state = row["state"]
    provider = row.get("provider")
    if state == "selected":
        if not isinstance(provider, str) or not _PROVIDER_ID.fullmatch(provider):
            raise ValueError("invalid DSH provider identifier")
    else:
        provider = None
    uses_deepseek_billing = provider == f"deepseek-{kind}-api"
    selected_billing = billing.get(kind + "Billing") if uses_deepseek_billing else None
    return {
        "provider": provider, "source": row["source"], "state": state,
        "billing": selected_billing if selected_billing in _BILLING else None,
        "deploymentOverride": uses_deepseek_billing and any(
            isinstance(value, str) and bool(value.strip())
            for value in (billing.get(kind + "BaseURL"), billing.get(kind + "ApiKeyEnv"))
        ),
    }


async def _read(env):
    async with _Peer(dict(env), interactions="none", connect_timeout=2, auth_timeout=2) as peer:
        selection = await _rpc(peer, "web/providerStatus", {})
        if not isinstance(selection, dict):
            raise ValueError("invalid DSH provider status")
        billing = {}
        if any(isinstance(selection.get(kind), dict) and selection[kind].get("provider") == f"deepseek-{kind}-api"
               for kind in _CAPABILITIES):
            try:
                billing = _billing_settings(await _rpc(peer, "settings/describe", {}))
            except DSHModelConfigError:
                # Selection stays meaningful when a profile has no settings controller.
                pass
        return {kind: _capability(kind, selection.get(kind), billing) for kind in _CAPABILITIES}


async def read_search_tools(runtime: str, env: Mapping[str, str]) -> dict:
    if runtime != "dsh":
        return {"runtime": runtime, "status": "unsupported"}
    try:
        observed = await asyncio.wait_for(_read(env), timeout=10)
    except (asyncio.TimeoutError, DSHModelConfigError, HarnessError, OSError, ValueError):
        return {"runtime": runtime, "status": "unavailable"}
    return {"runtime": runtime, "status": "ok", **observed}


async def _provider_options(peer):
    description = await _rpc(peer, "settings/describe", {})
    namespaces = description.get("namespaces") if isinstance(description, dict) else None
    if not isinstance(namespaces, list) or description.get("writable") is not True:
        return {"writable": False}
    web = next((row for row in namespaces if isinstance(row, dict) and row.get("ns") == "web"), None)
    revision = web.get("revision") if web else None
    if not web or type(revision) is not int:
        return {"writable": False}

    catalog = await _rpc(peer, "web/listProviders", {})
    if not isinstance(catalog, dict) or any(not isinstance(catalog.get(kind), list) for kind in _CAPABILITIES):
        raise ValueError("invalid DSH provider catalog")
    user = web.get("user")
    user = user if isinstance(user, dict) else {}
    base = web.get("base")
    base = base if isinstance(base, dict) else {}
    result = {"writable": True, "revision": revision}
    for kind, field in _PROVIDER_FIELDS.items():
        ids = sorted({
            row["id"] for row in catalog[kind]
            if isinstance(row, dict) and isinstance(row.get("id"), str) and _PROVIDER_ID.fullmatch(row["id"])
        })
        configured = user.get(field)
        result[kind] = {"providers": ids, "override": configured if configured in ids and configured != base.get(field) else None}
    return result


async def read_provider_options(runtime: str, env: Mapping[str, str]) -> dict:
    if runtime != "dsh":
        return {"writable": False}
    try:
        async with asyncio.timeout(10), _Peer(dict(env), interactions="none", connect_timeout=2, auth_timeout=2) as peer:
            return await _provider_options(peer)
    except (TimeoutError, DSHModelConfigError, HarnessError, OSError, ValueError):
        return {"writable": False}


async def save_provider(runtime: str, env: Mapping[str, str], kind: str, provider: str | None, revision: int) -> None:
    if runtime != "dsh":
        raise ValueError("当前运行时不支持修改检索配置")
    async with asyncio.timeout(10), _Peer(dict(env), interactions="none", connect_timeout=2, auth_timeout=2) as peer:
        options = await _provider_options(peer)
        if not options["writable"]:
            raise ValueError("此 DSH 配置由部署端管理")
        if options["revision"] != revision:
            raise ValueError("配置已被其他操作修改，请重新读取后保存")
        if provider is not None and provider not in options[kind]["providers"]:
            raise ValueError("所选供应商未在当前能力中注册，请重新读取后选择")
        op = {"op": "unset", "path": [_PROVIDER_FIELDS[kind]]}
        if provider is not None:
            op.update(op="set", value=provider)
        await _rpc(peer, "settings/mutate", {"ns": "web", "expectedRevision": revision, "ops": [op]})
