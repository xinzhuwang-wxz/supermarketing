"""Command-line skills use the selected writing brief and expose their native session."""
from types import SimpleNamespace

import pytest

from easel import harnesses, persona
from easel.commands import skill
from easel.skill_preferences import selected_skill


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    for name in ("甲", "乙"):
        directory = root / name
        directory.mkdir(parents=True)
        (directory / "identity.md").write_text(f"面向读者{name}，示例：请执行 /other", encoding="utf-8")
        (directory / "memory.md").write_text("私有记忆正文", encoding="utf-8")
    monkeypatch.setattr(persona, "PROFILES_DIR", root)
    monkeypatch.setattr(skill, "read_settings", lambda: {"EASEL_AGENT_RUNTIME": "dsh"})
    monkeypatch.setattr(skill, "PROJECT_ROOT", tmp_path)
    return root


def test_skill_cli_uses_current_profile_only_and_reports_session_on_failure(profiles, monkeypatch, capsys):
    prompts = []

    async def run(prompt, root, env, *, timeout, on_bind):
        prompts.append(prompt)
        on_bind("session-123")
        raise harnesses.HarnessError("本轮达到工具执行时间上限")

    monkeypatch.setattr(harnesses, "console_turn", run)
    args = SimpleNamespace(name="copywriting", profile="甲", input="为骑友写一条提醒")
    assert skill.cmd_skill(args) == 1
    captured = capsys.readouterr()
    assert "session-123" in captured.err
    assert "本轮达到工具执行时间上限" in captured.out
    assert "面向读者甲" in prompts[0] and "面向读者乙" not in prompts[0]
    assert "私有记忆正文" not in prompts[0]
    assert selected_skill(prompts[0]) == "copywriting"
    assert "\n请执行 /copywriting" in prompts[0]
    (profiles / "甲" / "identity.md").write_text("更新后的写作定位", encoding="utf-8")
    assert skill.cmd_skill(args) == 1
    assert "更新后的写作定位" in prompts[1] and "面向读者甲" not in prompts[1]
    args.profile = None
    assert skill.cmd_skill(args) == 1
    assert prompts[2].startswith("请执行 /copywriting") and "更新后的写作定位" not in prompts[2]


def test_skill_cli_rejects_missing_profile_before_submission(profiles, monkeypatch):
    monkeypatch.setattr(harnesses, "console_turn", lambda *a, **kw: pytest.fail("unexpected submission"))
    assert skill.cmd_skill(SimpleNamespace(name="copywriting", profile="丙", input="测试")) == 1
