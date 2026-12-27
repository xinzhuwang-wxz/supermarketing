"""Composition root for the local marketing services.

Business owners retain their transactions and storage. This adapter selects the
installed providers and mounts their HTTP interfaces in a deterministic order.
A module is installed once, even when it serves several collaboration surfaces.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
from types import MappingProxyType

from fastapi import APIRouter, Depends, FastAPI, routing

from easel.operating_model import Domain

# Supported older hosts materialize nested routes when including their router.
iter_route_contexts = getattr(routing, "iter_route_contexts", iter)


def _operations(routes):
    for route in iter_route_contexts(routes):
        for method in getattr(route, "methods", ()) or ():
            # A parameter name is not a separate endpoint. Keep converter distinctions.
            path = re.sub(r"\{[a-zA-Z_]\w*(?::(\w+))?\}", lambda m: "{:" + (m[1] or "str") + "}", route.path)
            yield method, path


@dataclass(frozen=True, slots=True)
class Module:
    name: str
    domain: Domain
    router: APIRouter
    dependencies: tuple = ()


@dataclass(frozen=True, slots=True)
class Services:
    directory: object
    calendar: object
    radar: object
    ideas: Callable
    current_account: Callable
    trends: Callable
    live_identity: Callable
    submit_allowed: Callable
    browser_draft_allowed: Callable
    publication_store: Callable
    channels: Callable
    verified_publication: Callable
    publication_identity: Callable
    browser_draft_read_allowed: Callable | None = None


class MarketingPlatform:
    """One set of business authorities per application, independent of the active browser."""

    def __init__(self, app: FastAPI, services: Services):
        self._app = app
        self.services = services
        self._installed = {}
        self._bindings = {}
        app.state.marketing = self

    @property
    def installed(self):
        return MappingProxyType(self._installed)

    def install(self, *modules: Module):
        # Reject duplicate command ownership before exposing even the first route in this group.
        # The original host also registers direct endpoints between groups. Include those
        # endpoints in the check without wrapping their handlers or changing route order.
        occupied = set()
        for action in _operations(self._app.routes):
            if action in occupied:
                raise ValueError(f"重复注册 {action[0]} {action[1]}")
            occupied.add(action)
        pending = {}
        names = set()
        for module in modules:
            if module.name in names or module.name in self._installed:
                raise ValueError(f"重复的业务模块 {module.name}")
            names.add(module.name)
            for action in _operations(module.router.routes):
                if action in occupied or action in pending:
                    raise ValueError(f"重复注册 {action[0]} {action[1]}")
                pending[action] = module.name
        for module in modules:
            self._app.include_router(module.router, dependencies=list(module.dependencies))
            self._installed[module.name] = module.domain
        self._bindings.update(pending)

    def mount_business(self):
        from easel import (
            account_matrix, candidate_routing, capture_planning, capture_returns, channel_capabilities,
            community, creative_versions, dispatch_authority, feedback_observations, improvement_trials,
            lead_radar, manual_deliveries, marketing_signals, scheduled_effects, sku_library,
            work_allocation, work_runs_api,
        )

        s = self.services
        directory = s.directory
        private = (Depends(marketing_signals.private_question_guard(directory, s.ideas)),)
        self.install(
            Module("accounts.matrix", Domain.OPERATIONS, account_matrix.routes(directory)),
            Module("channels.authority", Domain.OPERATIONS, dispatch_authority.routes(s.calendar.authority)),
            Module("channels.capabilities", Domain.OPERATIONS, channel_capabilities.routes(
                s.calendar, s.channels, check_submit=s.submit_allowed, check_live=s.live_identity,
                check_browser=s.browser_draft_allowed, check_browser_read=s.browser_draft_read_allowed,
                publication_store=s.publication_store)),
            Module("sources.radar", Domain.KNOWLEDGE, lead_radar.routes(
                s.radar, directory=lambda: directory, check_live=s.live_identity)),
            Module("assets.library", Domain.KNOWLEDGE, sku_library.routes(directory)),
            Module("capture.briefs", Domain.KNOWLEDGE, capture_planning.routes(directory)),
            Module("capture.returns", Domain.KNOWLEDGE, capture_returns.routes(directory)),
            Module("work.allocation", Domain.DECISION, work_allocation.routes(directory), private),
            Module("work.candidates", Domain.DECISION, candidate_routing.routes(directory), private),
            Module("work.signals", Domain.DECISION, marketing_signals.routes(
                directory.root, s.ideas, s.radar, s.current_account, directory=directory, trend_snapshot=s.trends),
                private),
            Module("work.runs", Domain.EXECUTION, work_runs_api.routes(directory)),
            Module("creative.versions", Domain.EXECUTION, creative_versions.routes(directory)),
            Module("publication.calendar", Domain.EXECUTION, scheduled_effects.routes(s.calendar)),
            Module("publication.manual", Domain.EXECUTION, manual_deliveries.routes(directory)),
            Module("feedback.observations", Domain.IMPROVEMENT, feedback_observations.routes(
                directory, s.verified_publication, s.publication_identity)),
            Module("feedback.community", Domain.IMPROVEMENT, community.routes(directory, s.ideas)),
            Module("improvement.trials", Domain.IMPROVEMENT, improvement_trials.routes(directory)),
        )

    def mount_workspace(self, web):
        # HTTP-only callbacks are supplied here, after the local host has initialized its adapters.
        from web import (
            ark_art, author_images, author_notifications, author_operations, author_products, author_voice,
            chat_editorial, editorial_desk, flow_schedule, manuscript_adapt, manuscript_cover_copy, manuscript_phone,
            manuscript_video, manuscript_wechat, manuscripts, operations_inbox, recovery_health,
            rsi, skills_flow, source_accounts, task_trace, wechat_readback, wechat_statistics,
        )

        directory = self.services.directory
        web.manuscript_drafts = manuscripts.manuscript_drafts
        api = manuscripts.ManuscriptAPI(web)
        self._app.state.manuscript_api = api
        renderer = APIRouter()
        manuscript_video.register_manuscript_video(renderer, lambda: web.OUTPUTS_DIR, web._require_restored_outputs)
        self.install(
            Module("editor.phone", Domain.EXECUTION, manuscript_phone.routes(web)),
            Module("editor.desk", Domain.EXECUTION, editorial_desk.routes(web)),
            Module("editor.chat", Domain.EXECUTION, chat_editorial.routes(web)),
            Module("workflow.canvas", Domain.DECISION, skills_flow.routes(web)),
            Module("improvement.methods", Domain.IMPROVEMENT, rsi.routes(web)),
            Module("workflow.schedule", Domain.EXECUTION, flow_schedule.routes(web)),
            Module("workspace.inbox", Domain.OPERATIONS, operations_inbox.routes(web)),
            Module("workspace.trace", Domain.OPERATIONS, task_trace.routes(web)),
            Module("workspace.recovery", Domain.OPERATIONS, recovery_health.routes(web)),
            Module("editor.manuscripts", Domain.EXECUTION, manuscripts.routes(web, api=api)),
            Module("editor.images", Domain.EXECUTION, author_images.routes(web)),
            Module("editor.voice", Domain.EXECUTION, author_voice.router),
            Module("editor.notifications", Domain.EXECUTION, author_notifications.routes(directory, web)),
            Module("accounts.products", Domain.OPERATIONS, author_products.routes(
                directory, web.api_publish_media_import, web._require_restored_outputs)),
            Module("sources.accounts", Domain.KNOWLEDGE, source_accounts.routes(directory, web._bound_analytics_identity)),
            Module("editor.adapt", Domain.EXECUTION, manuscript_adapt.router),
            Module("editor.cover", Domain.EXECUTION, manuscript_cover_copy.router),
            Module("editor.art", Domain.EXECUTION, ark_art.routes(web)),
            Module("editor.wechat", Domain.EXECUTION, manuscript_wechat.routes(web)),
            Module("publication.wechat.readback", Domain.EXECUTION, wechat_readback.router(web)),
            Module("feedback.wechat.statistics", Domain.IMPROVEMENT, wechat_statistics.router(web)),
            Module("accounts.operations", Domain.OPERATIONS, author_operations.routes(
                directory, lambda: (web._trend_registry(), web._TREND_SERVICE), web)),
            Module("editor.render", Domain.EXECUTION, renderer),
        )
