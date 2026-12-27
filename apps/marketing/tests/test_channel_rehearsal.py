"""Fixture gating checks do not use an authenticated account."""

from types import SimpleNamespace
import json

import pytest
from fastapi import HTTPException

from easel.channel_rehearsal import enabled, check_identity


def test_requires_explicit_disposable_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = SimpleNamespace(root=tmp_path / "operations")
    for name in ("operations", "outputs", "runtime"):
        monkeypatch.setenv(
            "SUPERMARKETING_" + name.upper() + "_DIR", str(tmp_path / name)
        )
    monkeypatch.setenv("SUPERMARKETING_RUN_FIXTURES", "1")
    assert not enabled(directory)
    (tmp_path / ".channel-rehearsal").touch()
    assert enabled(directory)
    monkeypatch.delenv("SUPERMARKETING_RUN_FIXTURES")
    assert not enabled(directory)
    monkeypatch.setenv("SUPERMARKETING_RUN_FIXTURES", "1")
    (tmp_path / "outputs").symlink_to(tmp_path / "other")
    assert not enabled(directory)


@pytest.mark.parametrize(
    "key", ["accountId", "generation", "subject", "platform", "mode", "credential"]
)
def test_rejects_foreign_offline_sample(tmp_path, key):
    binding = SimpleNamespace(
        account_id="a",
        generation=2,
        subject="A",
        platform="fixture",
        directory=tmp_path,
    )
    sample = dict(
        accountId="a",
        generation=2,
        subject="A",
        platform="fixture",
        mode="simulation",
        credential="invalid-fixture-a",
    )
    path = tmp_path / "rehearsal.json"
    path.write_text(json.dumps(sample))
    assert check_identity(binding) == sample
    sample[key] = "other"
    path.write_text(json.dumps(sample))
    with pytest.raises(HTTPException) as exc:
        check_identity(binding)
    assert exc.value.status_code == 409
