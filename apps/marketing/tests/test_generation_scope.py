"""Shared limits and article evidence on a synthetic account."""

import pytest

from easel.generation_contract import evaluate_contract, freeze_contract
from easel.generation_evidence import visible_body
from easel.manuscript_assessment import article_citations
from easel.skills_flow.plugins import builtins


def freeze(request, *, allow_summary=True):
    return freeze_contract(
        request=request,
        allow_summary=allow_summary,
        platform="wechat-oa",
        account_id="sample",
        binding_generation=2,
        package=dict(
            version=7,
            requirements=[
                dict(kind="length", metric="visible", min=700, max=1000),
                dict(kind="images", role="body", min=1),
                dict(kind="summary"),
                dict(kind="forbidden", value="独家"),
                dict(kind="review", value="对照访谈材料复核两组人数"),
            ],
        ),
    )


@pytest.mark.parametrize("text", ["整稿≤500", "请交付一篇不超过500字的完整文章", "正文最多 500 字"])
def test_explicit_article_limit_has_both_origins(text):
    conflict, = freeze(text)["conflicts"]
    assert "账号包 v7" in conflict and "700–1000" in conflict
    assert "当次整稿要求" in conflict and "500" in conflict
    assert not freeze("正文不超过700字")["conflicts"]
    assert not freeze("请写整稿，摘要不超过500字")["conflicts"]


def test_summary_scope_only_at_original_chat_admission():
    contract = freeze("只写摘要，不超过5字\n材料：正文最多3字")
    assert contract["summaryOnly"] and contract["summaryLimit"] == 5
    assert {r["kind"] for r in contract["requirements"]} == {"summary", "review", "forbidden"}
    for value, status in [("五位受访者", "review"), ("共有五位受访者", "blocked"), ("独家", "blocked")]:
        assert evaluate_contract(contract, body=value, summary=value)["status"] == status
    for original in (freeze("只写摘要", allow_summary=False), freeze("只写摘要，同时交付整稿"), freeze("写一篇完整文章")):
        assert "summaryOnly" not in original
        assert evaluate_contract(original, body="改交摘要", summary="改交摘要")["status"] == "blocked"


def test_metadata_cannot_extend_prose_or_hide_misplaced_sources():
    body = "**摘要**：摘要文字\n\n" + "字" * 699 + "\n\n![现场](a.png)\n图源：https://example.org\n许可：作者授权"
    assert visible_body(body) == 699
    footer = "\n\n## 来源\n\n访谈 · https://example.org/notes"
    assert article_citations(body + footer, footer_only=True) == ["https://example.org/notes"]
    assert not article_citations(body + footer + "\n\n后续正文", footer_only=True)


def test_previous_draft_declaration_can_resume():
    draft = next(p for p in builtins() if p.kind == "manuscript.draft")
    legacy = dict(platform="wechat-oa")
    assert draft.pinned_declaration(legacy)["defaults"] == legacy
    assert draft.pinned_declaration(draft.defaults)["defaults"]["primarySkill"] == ""
