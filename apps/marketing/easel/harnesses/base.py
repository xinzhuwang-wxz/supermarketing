# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Internal contract for agent harness integrations."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Protocol


class HarnessError(Exception):
    pass


Emit = Callable[[str, str], None]
Ask = Callable[..., Awaitable[dict[str, list[str]]]]
Bind = Callable[[str], None]


@dataclass(frozen=True)
class Descriptor:
    id: str
    label: str
    protocol: str
    install_hint: str


@dataclass(frozen=True)
class RunRequest:
    prompt: str
    cwd: Path
    env: dict[str, str]
    native_id: str = ""
    model: str = ""
    sandbox: str = "workspace-write"
    timeout: int = 1800
    command: tuple[str, ...] = ()
    session_key: str = ""
    codex_auto_approve: bool = False
    continued_call_id: str = ""
    continued_answers: dict[str, list[str]] = field(default_factory=dict)
    node_request_id: str = ""
    # Only explicit, read-only DSH image reviews may attach these metadata-free JPEG previews.
    review_images: tuple[bytes, ...] = field(default=(), repr=False)
    frozen_skill: bool = False
    suppress_preferences: bool = False
    presented_file: Callable[[str], None] | None = field(default=None, repr=False, compare=False)
    expected_route: tuple[str, str] | None = None


class Adapter(Protocol):
    descriptor: Descriptor

    async def run(self, request: RunRequest, emit: Emit, ask: Ask, bind: Bind) -> None: ...
