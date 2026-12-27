"""Source adapters and optional observers for the shared manuscript workflow."""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException

from easel.manuscript_projection import (
    SOURCES as _SOURCES,
    ManuscriptSource as ManuscriptSource,
    missing_cover as missing_cover,
    source_issues,
)


def require_source(item: dict):
    issue = source_issues([item]).get(item["id"])
    if issue:
        raise HTTPException(*issue)


@dataclass(frozen=True)
class ManuscriptExtension:
    on_confirmation: Callable[[dict, dict, str], None]
    project: Callable[[dict, bool], dict]
    on_edit: Callable[[dict], None]
    enabled: Callable[[], bool]


_PLUGINS: tuple[ManuscriptExtension, ...] = ()


def installed() -> tuple[ManuscriptExtension, ...]:
    return tuple(plugin for plugin in _PLUGINS if plugin.enabled())


def project_items(items: list[dict]) -> list[dict]:
    issues = source_issues(items)
    projectors = [(plugin.project, plugin.enabled()) for plugin in _PLUGINS]
    result = []
    for saved_item in items:
        item = dict(saved_item)
        # Disabled plugins may still have private state from previous runs.
        for project, enabled in projectors:
            item = project(item, enabled)
        source = _SOURCES.get(item["source"])
        if source is not None:
            item["originalMediaHasCover"] = not source.missing_cover(item, item)
        if item["id"] in issues:
            item["sourceBlock"] = issues[item["id"]][1]
        result.append(item)
    return result


def content_changed(variant: dict):
    for plugin in _PLUGINS:
        plugin.on_edit(variant)
