"""Managed launcher settings for the DSH per-turn tool budget."""
from __future__ import annotations

import json
from pathlib import Path


BUDGET_FILE = "tool-budget.json"
BUDGET_ENV = {"maxCalls": "SUPERMARKETING_MAX_TOOL_CALLS",
              "timeoutMs": "SUPERMARKETING_TOOL_TIMEOUT_MS"}


def validate_tool_budget(budget: dict) -> dict:
    if not isinstance(budget, dict) or (budget and budget.keys() != BUDGET_ENV.keys()):
        raise RuntimeError("启用工具预算须同时配置调用次数和超时毫秒")
    if budget and (type(budget["maxCalls"]) is not int or type(budget["timeoutMs"]) is not int
                   or not 0 <= budget["maxCalls"] <= 10000 or not 1 <= budget["timeoutMs"] <= 3600000):
        raise RuntimeError("工具预算调用次数应为 0–10000 的整数，超时应为 1–3600000 毫秒")
    return budget


def tool_budget_path(env, runtime: Path) -> Path:
    operations = Path(env.get("SUPERMARKETING_OPERATIONS_DIR") or runtime / "operations")
    return operations / BUDGET_FILE


def migrate_tool_budget(env, runtime: Path) -> None:
    """Copy a legacy saved budget into the operations backup scope once."""
    target = tool_budget_path(env, runtime)
    legacy = runtime / BUDGET_FILE
    if target.exists() or not legacy.is_file():
        return
    stored_env = {key: value for key, value in env.items() if key not in BUDGET_ENV.values()}
    try:
        stored = tool_budget_settings(stored_env, runtime)
    except RuntimeError:
        if any(env.get(key) for key in BUDGET_ENV.values()):
            return
        raise
    from .harnesses.store import write_json

    write_json(target, stored)


def tool_budget_settings(env, runtime: Path | None = None) -> dict:
    """Prefer explicit deployment limits, then read the managed launcher file."""
    if any(env.get(name) for name in BUDGET_ENV.values()):
        try:
            return validate_tool_budget({field: int(env[name]) for field, name in BUDGET_ENV.items() if env.get(name)})
        except ValueError:
            raise RuntimeError("工具预算配置必须为整数") from None
    if runtime is None:
        return {}
    for path in (tool_budget_path(env, runtime), runtime / BUDGET_FILE):
        try:
            return validate_tool_budget(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise RuntimeError("工具预算配置文件无法读取") from None
    return {}


REQUESTED_ENV = "SUPERMARKETING_DSH_REQUESTED_TOOL_BUDGET"
LEGACY_ENV = "SUPERMARKETING_DSH_ACTIVE_TOOL_BUDGET"
RECOVERY = ("DSH 未确认每轮工具预算，已暂停新任务。请核对工具预算并重启 DSH。"
            "若仍失败，请在仓库根目录执行 pnpm --filter @supermarketing/app build:dsh 后重启。")


def requested_budget(env) -> dict:
    """The launch snapshot is an expectation. Only the live Host verifies activation."""
    raw = env.get(REQUESTED_ENV, env.get(LEGACY_ENV))
    if raw is None:
        return tool_budget_settings(env)
    try:
        return validate_tool_budget(json.loads(raw))
    except (TypeError, ValueError):
        raise RuntimeError("工具预算启动参数无法读取") from None


def budget_entries(app: Path, budget: dict) -> list[dict]:
    """The gate remains independent of the optional compiled plugin's load state."""
    plugin = app / "dsh/lib/tool-budget.mjs"
    entries = []
    if budget or plugin.is_file():
        entries.append({"id": "marketing-tool-budget", "name": plugin.resolve().as_uri(), "config": budget})
    if budget:
        entries.extend([
            {"id": "marketing-budget-gate", "name": (app / "dsh/tool-budget-gate.mjs").resolve().as_uri()},
            {"id": f"marketing-budget-status-{budget['maxCalls']}-{budget['timeoutMs']}",
             "name": (app / "dsh/tool-budget-status.mjs").resolve().as_uri()},
        ])
    return entries


def inventory_state(snapshot, budget: dict) -> str:
    """Match one active Loader entry per module, excluding unrelated preset rows."""
    if not budget:
        return "disabled"
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("entries"), list):
        return "unknown"
    rows = snapshot["entries"]
    app = Path(__file__).resolve().parents[1]

    def mounted(entry):
        matches = [row for row in rows if isinstance(row, dict)
                   and row.get("entryId") in (entry["id"], "include:" + entry["id"])]
        return (len(matches) == 1 and matches[0].get("enabled") is True
                and matches[0].get("moduleName") == entry["name"]
                and matches[0].get("fiberPhase") == "active")

    plugin, gate, confirmation = budget_entries(app, budget)
    if not mounted(gate):
        return "unsafe"
    if not mounted(plugin) or not mounted(confirmation):
        return "blocked"
    return "active"


async def budget_state(env, budget, *, peer=None):
    """Use the authenticated read-only inventory without starting a session."""
    import asyncio

    from .harnesses.base import HarnessError
    from .harnesses.dsh import _Peer

    if not budget:
        return "disabled"
    try:
        async with asyncio.timeout(5):
            if peer is None:
                async with _Peer(env, interactions="none", connect_timeout=1, auth_timeout=2) as reader:
                    snapshot = await reader.call("pluginInventory/list", {})
            else:
                snapshot = await peer.call("pluginInventory/list", {})
        return inventory_state(snapshot, budget)
    except (HarnessError, OSError, ValueError, TimeoutError, TypeError):
        return "unknown"


async def require_tool_budget(env, peer):
    from .harnesses.base import HarnessError

    try:
        budget = requested_budget(env)
    except RuntimeError:
        raise HarnessError(RECOVERY) from None
    if budget and await budget_state(env, budget, peer=peer) != "active":
        raise HarnessError(RECOVERY)
