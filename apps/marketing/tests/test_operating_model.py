"""Verify shared authority and real business connections without service credentials."""

import ast
from copy import deepcopy
from pathlib import Path

from fastapi import APIRouter
import pytest

from easel import operations_inbox as inbox
from easel.operating_model import Domain, RECORDS, Scope, ScopeChanged, connections, digest
from web import app as web
from web.marketing_platform import Module


def test_business_modules_can_run_without_importing_the_http_host():
    root = Path(inbox.__file__).parent
    reverse = []
    for source in root.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [entry.name for entry in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] == "web" for name in names):
                reverse.append((str(source.relative_to(root)), node.lineno))
    assert not reverse, "Inject host capabilities through the application composition root"


def test_one_registration_per_operation_and_one_owner_per_projection():
    registry = web.app.state.marketing
    assert set(registry.installed.values()) == set(Domain)
    assert set(inbox.COMMON) | set(inbox.WORKSPACE) | set(inbox.ACCOUNT) | {"decision"} == set(RECORDS)
    assert registry.services.directory is web.OPERATING_ACCOUNTS
    assert registry.services.calendar is web.CREATIVE_CALENDAR
    assert registry.services.calendar.authority is web.DISPATCH_AUTHORITY
    assert web.app.state.manuscript_api.web is web
    before = tuple(web.app.routes)
    with pytest.raises(ValueError, match="重复的业务模块"):
        registry.install(Module("editor.manuscripts", Domain.IMPROVEMENT, APIRouter()))
    duplicate = APIRouter()
    duplicate.get("/api/operations-inbox/window")(lambda: [])
    nested = APIRouter()
    nested.include_router(duplicate)
    with pytest.raises(ValueError, match="重复注册"):
        registry.install(Module("first", Domain.KNOWLEDGE, APIRouter()), Module("bad", Domain.KNOWLEDGE, nested))
    assert tuple(web.app.routes) == before and not {"bad", "first"}.intersection(registry.installed)


def test_host_and_plugin_routes_share_one_namespace_even_with_renamed_parameters():
    registry = web.app.state.marketing
    before = tuple(web.app.routes)
    for path in ("/api/status", "/api/skill/{custom_name}", "/api/ideas/requests/{id:str}"):
        conflict = APIRouter()
        conflict.get(path)(lambda: [])
        with pytest.raises(ValueError, match="重复注册"):
            registry.install(Module("conflicting", Domain.KNOWLEDGE, conflict))
    assert tuple(web.app.routes) == before and "conflicting" not in registry.installed


def test_identity_includes_kind_revision_selected_account_and_generation():
    scope = Scope("A", 2)
    task = inbox.row("version", "1", "不唯一的标题", "waiting", "待审核", "审阅", "#/ideas", revision=3, generation=2)
    view = {"accountId": "A", "items": [task], "unavailable": []}
    marker = digest(task)
    assert scope.resolve(view, "version", "1", revision="3", marker=marker) is task
    assert scope.can_discuss(task)
    with pytest.raises(ScopeChanged):
        Scope("B", 2).resolve(view, "version", "1", revision="3")
    with pytest.raises(ScopeChanged):
        Scope("A", 3).resolve(view, "version", "1", revision="3")
    assert not scope.can_discuss({**task, "generation": 1})
    for change in ({"revision":"4"}, {"operationId":"changed"}, {"result":"结果已变化"}):
        with pytest.raises(ScopeChanged):
            scope.resolve({**view, "items":[{**task, **change}]}, "version", "1", revision="3", marker=marker)
    with pytest.raises(LookupError):
        scope.resolve({**view, "items":[task, deepcopy(task)]}, "version", "1", revision="3")
    with pytest.raises(LookupError):
        scope.resolve({**view, "unavailable":["version"]}, "version", "1", revision="3")


def test_direct_links_win_over_similar_names_and_other_versions():
    scope = Scope("A", 0)
    def task(kind, key, generation=0, **fields):
        return inbox.row(kind, key, "同名", "done", "已记录", "查看", "#/ideas",
                         generation=generation, context=fields)
    target = task("delivery", "d1", 工作="w", 作品版本="v1")
    same = task("version", "v1", 工作="w")
    feedback = task("feedback", "p", 工作="w", 交付="d1")
    unrelated = task("version", "v2", 工作="w")
    view = {"items":[target, unrelated, task("run", "old", 1, 工作="w"), same, feedback,
                     task("version", "other", 工作="w2")], "unavailable":[]}
    assert connections(scope, view, target) == [("version", same), ("observed", feedback), ("work", unrelated)]
    view["unavailable"] = ["feedback"]
    assert all(row["id"] != "p" for _, row in connections(scope, view, target))
