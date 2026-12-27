from copy import deepcopy

import pytest

from easel import asset_neighbors as neighbors


def asset(key, *texts, ratings=()):
    return {
        "id": key,
        "fragments": [
            dict(version=i, text=text, kind="动作", seconds=[2, 8])
            for i, text in enumerate(texts, 1)
        ],
        "assessments": list(ratings),
    }


def rating(purpose, fragment=None, decision="采纳", **extra):
    return dict(
        purpose=purpose, fragment=fragment, decision=decision, revision=1, **extra
    )


def test_rank_bilingual_text_and_exact_purpose_without_raw_evidence():
    seed = asset("source", "水杯旋盖 Ｄｅｍｏ", ratings=[rating("使用教程")])
    exact = asset("exact", "墙面", "demo 水杯旋盖", ratings=[rating("使用教程", 2)])
    candidates = [
        asset("purpose", "海浪", ratings=[rating("使用教程")]),
        asset("partial", "水杯旋盖特写"),
        asset("words", "demo demo DEMO 水杯旋盖"),
        exact,
        seed,
    ]
    before = deepcopy(candidates)
    hits = neighbors.rank(seed, candidates)
    assert candidates == before
    assert [hit["id"] for hit in hits] == ["exact", "words", "partial", "purpose"]
    assert hits[0] == dict(id="exact", fragment=2, sharedPurpose=True, score=1)
    assert hits[1] == dict(id="words", fragment=1, sharedPurpose=False, score=0.7)
    assert hits[-1] == dict(id="purpose", fragment=None, sharedPurpose=True, score=0.3)
    assert all(set(h) == set(hits[0]) and 0 < h["score"] <= 1 for h in hits)


def test_focus_uses_only_active_fragment_and_its_own_and_whole_ratings():
    seed = asset(
        "s",
        "mountains",
        "rainfall",
        ratings=[
            rating("travel", 1),
            rating("Ｓｏｕｎｄ   TRACK", 2),
            rating("宣传"),
            rating("过期", 3),
        ],
    )
    candidates = [
        asset("a", "mountains", ratings=[rating("travel")]),
        asset("b", "rainfall"),
        asset("c", "山景", "河流", ratings=[rating("sound track", 2)]),
        asset("d", ratings=[rating("宣传")]),
        asset("e", ratings=[rating("过期")]),
    ]
    hits = neighbors.rank(seed, candidates, fragment=2)
    assert [(h["id"], h["fragment"]) for h in hits] == [("b", 1), ("c", 2), ("d", None)]
    assert neighbors.rank(seed, candidates, fragment=3) == []
    assert {h["id"] for h in neighbors.rank(seed, candidates)} == set("abcd")


@pytest.mark.parametrize("decision", ["限制", "拒绝"])
def test_negative_evidence_is_never_a_signal(decision):
    seed = asset("s", "教程", ratings=[rating("开箱")])
    blocked = rating("开箱", 1, decision, reason="教程", evidence="教程")
    candidate = asset("c", "展台", ratings=[blocked, rating("开箱", 1, state="历史")])
    assert neighbors.rank(seed, [candidate]) == []
    assert neighbors.rank(candidate, [seed]) == []
    candidate["fragments"][0]["text"] = "教程"
    assert neighbors.rank(seed, [candidate]) == [
        dict(id="c", score=0.7, sharedPurpose=False, fragment=1)
    ]
    seed["assessments"].append(blocked)
    assert (
        neighbors.rank(seed, [asset("d", ratings=[rating("开箱")])], fragment=1) == []
    )


def test_no_fallback_to_metadata_empty_labels_or_incidental_matches():
    seed = asset("s", "动作 水杯 cup 2026", ratings=[rating("   "), rating("——")])
    other = asset("b", "水、杯 cupcake 2026", ratings=seed["assessments"])
    other.update(title="水杯", filename="cup", source="动作")
    assert neighbors.rank(seed, [other]) == []
    assert neighbors.rank(asset("empty", " "), [seed]) == []
    long = "cup " + " ".join(f"other{i}" for i in range(80))
    assert neighbors.rank(seed, [asset("weak", long)]) == []


def test_best_pair_stable_ties_duplicate_ids_and_rebuild():
    seed = asset("s", "音频", "雨声")
    a = asset("a", "雨声", "雨声")
    b = asset("b", "音频")
    candidates = [b, asset("a", "雨声伴奏"), a, asset("s", "雨声")]
    hits = neighbors.rank(seed, candidates)
    assert [(h["id"], h["fragment"]) for h in hits] == [("a", 1), ("b", 1)]
    a["fragments"].reverse()
    assert neighbors.rank(seed, candidates[::-1]) == hits
    a["fragments"].clear()
    assert neighbors.rank(seed, [a]) == []


def test_large_seed_keeps_newest_and_explicit_selection(monkeypatch):
    monkeypatch.setattr(neighbors, "_MAX_SEED_FRAGMENTS", 1)
    seed = asset("s", "雨声", "海浪")
    seed["fragments"].reverse()
    candidates = [asset("old", "雨声"), asset("new", "海浪")]
    assert [h["id"] for h in neighbors.rank(seed, candidates)] == ["new"]
    assert [h["id"] for h in neighbors.rank(seed, candidates, fragment=1)] == ["old"]


def test_similarity_and_shared_purpose_must_come_from_same_pair():
    seed = asset("s", "海浪", "话筒", ratings=[rating("宣传", 2)])
    candidate = asset("c", "海浪", "船舶", ratings=[rating("宣传", 1)])
    assert neighbors.rank(seed, [candidate]) == [
        dict(id="c", score=0.7, sharedPurpose=False, fragment=1)
    ]
    seed["assessments"] = [rating("宣传")]
    assert neighbors.rank(seed, [candidate]) == [
        dict(id="c", score=1, sharedPurpose=True, fragment=1)
    ]


def test_large_rating_set_never_admits_partial_positive_evidence(monkeypatch):
    monkeypatch.setattr(neighbors, "_MAX_RATINGS", 1)
    seed = asset("s", "雨声", ratings=[rating("宣传")])
    candidate = asset("c", "雨声", ratings=[rating("宣传"), rating("宣传", 1, "限制")])
    assert neighbors.rank(seed, [candidate]) == [
        dict(id="c", score=0.7, sharedPurpose=False, fragment=1)
    ]
