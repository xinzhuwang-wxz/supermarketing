"""Offline regression checks for the public library example and handoff rules."""

import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "library.py"


def run_example(tmp_path, *args):
    # Even a regression in the example must not point at an installed instance.
    env = {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "EASEL_PUBLISH_MODE": "automated"}
    for name in ("OUTPUTS", "OPERATIONS", "RUNTIME"):
        env[f"SUPERMARKETING_{name}_DIR"] = str(tmp_path / name)
    return subprocess.run(
        [sys.executable, "-I", str(EXAMPLE), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=45,
    )


def test_library_reopens_original_requests_and_exports_only_selected_account(tmp_path):
    destination = tmp_path / "handoff"
    result = run_example(tmp_path, "--output", destination)
    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == [destination]
    summary = json.loads((destination / "summary.json").read_text(encoding="utf-8"))
    assert summary == json.loads(result.stdout)
    assert summary["mode"] == "manual"
    first, second = summary["drafts"]
    assert first["ideaId"] == second["ideaId"]
    for field in ("accountId", "manuscriptId", "variantId", "title", "package"):
        assert first[field] != second[field]
    for draft, other in [(first, second), (second, first)]:
        assert draft["revision"] == draft["edit"]["revision"] == 2
        assert draft["edit"]["reviewInvalidated"]
        with ZipFile(destination / draft["package"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["accountId"] == draft["accountId"]
            assert manifest["bindingGeneration"] == draft["bindingGeneration"]
            assert manifest["status"] == "ready_for_manual_submission"
            assert draft["name"] in archive.read("使用说明.txt").decode()
            assert summary["source"]["note"] in archive.read("body.txt").decode()
            preview = archive.read("article.html").decode()
            assert draft["title"] in preview
            assert other["title"] not in preview


def test_library_defaults_to_cleanup_and_refuses_existing_directory(tmp_path):
    result = run_example(tmp_path)
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.iterdir())
    existing = tmp_path / "library.zip"
    existing.write_bytes(b"keep")
    assert run_example(tmp_path, "--output", tmp_path).returncode != 0
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"keep"


def test_manual_by_default_and_unreviewed_export_blocked(tmp_path):
    from easel.manual_publish import build_package, publishing_mode

    assert publishing_mode({}) == "manual"
    assert publishing_mode({"EASEL_PUBLISH_MODE": "auto"}) == "manual"
    with pytest.raises(ValueError, match="审核"):
        build_package(tmp_path, "wechat-oa", "Workshop", "A draft", "", [], reviewed=False)
    assert not list(tmp_path.rglob("*.zip"))
