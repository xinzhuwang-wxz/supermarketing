"""Project the local FFmpeg capabilities used by media review and production."""

import os
import re
import shutil
import subprocess

from .runtime_control import RuntimeControlError, media_environment


CAPTION_FILTERS = frozenset(("ass", "subtitles", "drawtext"))


def _output(executable, argument, env):
    try:
        result = subprocess.run([executable, "-hide_banner", argument], capture_output=True,
                                text=True, errors="replace", timeout=3, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _entries(executable, argument, env):
    output = _output(executable, argument, env)
    if output is None:
        return None
    # FFmpeg lists each row as capability flags, an identifier, and a description.
    flags = r"[TSC.]{2,3}" if argument == "-filters" else r"[DE]+"
    result = set()
    for item in re.finditer(rf"^\s*{flags}\s+([A-Za-z0-9_,]+)\s+\S", output, re.MULTILINE):
        result.update(item[1].split(","))
    return result or None


def _locate(tool, env):
    return shutil.which(tool, path=env.get("PATH", os.defpath))


def _version(tool, executable, env):
    if not executable:
        return {"state": "missing", "version": None}
    output = _output(executable, "-version", env)
    match = re.match(rf"{tool} version ([A-Za-z0-9][A-Za-z0-9._+-]{{0,79}})(?:\s|$)", output or "")
    if match is None:
        return {"state": "error", "version": None}
    return {"state": "ready", "version": match[1]}


def framehash_supported(env):
    """Return an explicit answer when the selected build's muxer list is readable."""
    executable = _locate("ffmpeg", env)
    entries = _entries(executable, "-muxers", env) if executable else None
    return None if entries is None else "framehash" in entries


def media_capabilities(environment):
    try:
        env = media_environment(environment)
    except RuntimeControlError:
        return {
            "state": "unavailable", "source": "configured",
            "tools": {tool: {"state": "error", "version": None} for tool in ("ffmpeg", "ffprobe")},
            "framehash": None, "missingFilters": None,
        }
    paths = {tool: _locate(tool, env) for tool in ("ffmpeg", "ffprobe")}
    tools = {tool: _version(tool, executable, env) for tool, executable in paths.items()}
    framehash = None
    missing = None
    if tools["ffmpeg"]["state"] == "ready":
        framehash = framehash_supported(env)
        filters = _entries(paths["ffmpeg"], "-filters", env)
        if filters is not None:
            missing = sorted(CAPTION_FILTERS - filters)
    if any(tool["state"] != "ready" for tool in tools.values()):
        state = "unavailable"
    else:
        state = "ready" if framehash is True and missing == [] else "limited"
    return {
        "state": state, "source": "configured" if env.get("SUPERMARKETING_MEDIA_BIN") else "system",
        "tools": tools, "framehash": framehash, "missingFilters": missing,
    }
