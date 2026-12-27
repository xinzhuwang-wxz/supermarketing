# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Conservative automatic approval of ordinary Codex requests."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from .base import RunRequest


def _inside_workspace(value: str, root: Path) -> bool:
    try:
        path = Path(value)
        if not path.is_absolute():
            path = root / path
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


# Limit options to forms that cannot introduce another input, redirect output,
# invoke a helper, dereference links during traversal or consume arbitrary argv.
_FLAGS = {
    "pwd": "LP", "ls": "aAldh1tSr", "cat": "benstuv", "head": "qv", "tail": "qv",
    "wc": "clmw", "stat": "", "grep": "EinFvwclhx", "rg": "inFvwclxS",
}
_GIT_FLAGS = {
    "status": {"--short", "--branch", "--porcelain", "-s", "-b", "-sb"},
    "diff": {"--stat", "--cached", "--staged", "--name-only", "--name-status", "--check"},
    "log": {"--oneline", "--stat", "--graph", "--decorate", "--no-merges"},
    "show": {"--stat", "--oneline", "--name-only", "--name-status"},
}


def _ordinary_git(args: list[str]) -> bool:
    if not args:
        return False
    action, *options = args
    if action == "fetch":
        # Keep the existing named remote + branch form, never a filesystem URL.
        return (len(options) <= 2 and (not options or re.fullmatch(r"[\w][\w.-]*", options[0]) is not None)
                and (len(options) < 2 or (re.fullmatch(r"[\w][\w./-]*", options[1]) is not None
                                          and ".." not in options[1])))
    return action in _GIT_FLAGS and all(
        arg in _GIT_FLAGS[action] or (action == "log" and re.fullmatch(r"-\d+", arg))
        or (action in ("diff", "log", "show") and re.fullmatch(r"HEAD|[A-Fa-f0-9]{7,40}", arg))
        for arg in options
    )


def _read_target(root: Path, cwd: Path, raw: str, tool: str) -> bool:
    if not raw or raw == "-":
        return False
    try:
        candidate = cwd / raw
        path = candidate.resolve(strict=True)
        for part in path.relative_to(root).parts:
            name = part.casefold()
            if (name.startswith(".") or name in {"_login", "_harness", "_inbox", "id_rsa", "id_ed25519"}
                    or name.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))
                    or re.search(r"(?:^|[-_.])(credentials?|secrets?|cookies?|tokens?|authorization)(?:[-_.]|$)", name)):
                return False
        return path.is_file() or (tool in ("ls", "stat", "rg") and path.is_dir())
    except (OSError, RuntimeError, ValueError):
        return False


def _ordinary_read(tokens: list[str], cwd: Path, root: Path) -> bool:
    tool, *args = tokens
    if tool not in _FLAGS:
        return False
    files_only = False
    while args and args[0].startswith("-"):
        option = args.pop(0)
        if option == "--":
            break
        if tool == "rg" and option == "--files":
            files_only = True
        elif tool in ("head", "tail") and option in ("-n", "-c"):
            if not args or not args.pop(0).isdigit():
                return False
        elif tool in ("head", "tail") and re.fullmatch(r"-(?:[nc])?\d+", option):
            continue
        elif option == "-" or any(letter not in _FLAGS[tool] for letter in option[1:]):
            return False
    if any(arg.startswith("-") for arg in args):
        return False
    if tool == "pwd":
        return not args
    if tool in ("grep", "rg") and not files_only:
        if not args:
            return False
        args.pop(0)  # A single literal argv operand is the pattern.
    if not args:
        return tool == "ls"
    for arg in args:
        if not _read_target(root, cwd, arg, tool):
            return False
        if tool == "rg" and not files_only and (cwd / arg).is_dir():
            # An implicit recursive read may otherwise include private files
            # that would be refused as direct operands. Leave deeper trees to
            # explicit approval, without walking an unbounded repository.
            try:
                with os.scandir(cwd / arg) as entries:
                    for entry in entries:
                        if not entry.name.startswith(".") and not _read_target(root, cwd, entry.path, "cat"):
                            return False
            except OSError:
                return False
    return True


def can_auto_approve(method: str, params: dict, request: RunRequest) -> bool:
    if not request.codex_auto_approve:
        return False
    if method == "item/fileChange/requestApproval":
        root = params.get("grantRoot")
        return (request.sandbox == "workspace-write" and isinstance(root, str)
                and bool(root) and _inside_workspace(root, request.cwd))
    if method != "item/commandExecution/requestApproval" or params.get("additionalPermissions"):
        return False
    decisions = params.get("availableDecisions")
    if decisions is not None and (not isinstance(decisions, list) or "accept" not in decisions):
        return False
    if params.get("kind", "command") != "command":
        return False
    command = params.get("command")
    if not isinstance(command, str) or not command.strip():
        return False
    raw_cwd = params.get("cwd", ".")
    if not isinstance(raw_cwd, str) or not raw_cwd:
        return False
    try:
        workspace = request.cwd.resolve(strict=True)
        cwd = (workspace / raw_cwd).resolve(strict=True)
        if not cwd.is_dir() or not _read_target(workspace, workspace, str(cwd), "ls"):
            return False
    except (OSError, RuntimeError, ValueError):
        return False
    for _ in range(3):
        # Inspect wrappers before split, which removes quoting and escapes.
        if re.search(r"[;&|<>\x00-\x1f`$~*?={}\[\]#!\\()]", command):
            return False
        try:
            tokens = shlex.split(command)
        except ValueError:
            return False
        if len(tokens) == 3 and tokens[0] in (
                "bash", "sh", "zsh", "/bin/bash", "/bin/sh", "/bin/zsh",
                "/usr/bin/bash", "/usr/bin/sh", "/usr/bin/zsh") and tokens[1] in ("-c", "-lc"):
            command = tokens[2]
            continue
        break
    else:
        return False
    if not tokens:
        return False
    if tokens[0] == "git":
        return _ordinary_git(tokens[1:])
    if tokens[0] == "rg" and request.env.get("RIPGREP_CONFIG_PATH"):
        return False
    return _ordinary_read(tokens, cwd, workspace)
