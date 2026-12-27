"""Bind a UI request to a business scope. A reference is never a bearer credential."""

from fastapi import HTTPException

from easel import operating_accounts_api, operations_inbox
from easel.operating_model import Scope, ScopeChanged


def generation(web, request, account):
    directory = web.OPERATING_ACCOUNTS
    if (
        operating_accounts_api.selected_account(directory, request) or ""
    ) != account:
        raise HTTPException(403, "经营账号已切换，请刷新任务列表")
    if not account:
        return None
    selected = directory.get(account)
    current = selected["bindingGeneration"]
    if (
        selected["bound"]
        and "identity" not in directory.binding_status(account, current)["actions"]
    ):
        raise HTTPException(403, "经营账号授权已失效，请核对绑定")
    return current


def checked_scope(web, request, account, expected):
    if request.headers.get("X-Flow-Grant") or request.headers.get("X-Editorial-Grant"):
        raise HTTPException(403, "请使用本机操作员工作台查看原任务")
    actual = generation(web, request, account)
    if actual != expected:
        raise HTTPException(409, "账号绑定已变化，请刷新工作台")
    return Scope(account, actual)


def resolve_task(web, scope, kind, identity, *, revision, marker="", expected=None):
    """The same read supplies the selected row and all its allowed neighbours."""
    snapshot = operations_inbox.entries(web, scope.account, include_decisions=True)
    try:
        item = scope.resolve(snapshot, kind, identity, revision=revision, marker=marker, expected=expected)
    except ScopeChanged as exc:
        raise HTTPException(409, str(exc)) from None
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    return snapshot, item
