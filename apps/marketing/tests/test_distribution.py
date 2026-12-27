"""Offline distribution checks for the bundled catalog and manual delivery defaults."""

import json
from pathlib import Path
import subprocess
import sys
import tomllib

from easel import __version__
from easel.generation_capabilities import catalog
from easel.manual_publish import PLATFORMS, publishing_mode

APP = Path(__file__).resolve().parents[1]


def test_release_metadata_and_channel_defaults():
    root = APP.parents[1]
    version = tomllib.loads((APP / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert version == __version__
    for project in (APP, root):
        assert json.loads((project / "package.json").read_text())["version"] == version
    assert len(PLATFORMS) == 10
    assert publishing_mode({}) == publishing_mode({"EASEL_PUBLISH_MODE": "invalid"}) == "manual"
    assert publishing_mode({"EASEL_PUBLISH_MODE": "automated"}) == "automated"
    assert (APP / "agents/workspace/AGENTS.md").is_file()
    assert (APP / "agents/tool-budget/budget.mjs").is_file()


def test_every_shipped_skill_has_a_unique_declared_outcome():
    installed = {p.parent.name for p in (APP / "skills/builtin").glob("*/SKILL.md")}
    rows = catalog(APP / "skills")
    assert len(rows) == len(installed) > 0
    assert {r["name"] for r in rows} == installed
    assert all(row["output"] and row["checks"] and row["authority"] for row in rows)
    by_id = {row["name"]: row for row in rows}
    assert "人工交接" in by_id["skill-douyin-upload"]["output"]


def test_remote_draft_needs_deliberate_confirmation_before_file_or_network_access(tmp_path):
    command = APP / "skills/shared/scripts/weixin_mp_stats.py"
    run = subprocess.run(
        [sys.executable, "-B", str(command), "publish", "--cover", "absent.png",
         "--title", "Library workshops", "--html", "absent.html"],
        env={"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)},
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
    )
    assert run.returncode == 2
    result = json.loads(run.stdout)
    assert result["notSubmitted"] is True and result["success"] is False
    assert not list(tmp_path.iterdir())
