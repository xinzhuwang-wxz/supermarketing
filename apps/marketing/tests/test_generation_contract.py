"""Offline synthetic generation, account version and review boundary regressions."""

from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from easel import operating_accounts_api
from easel.account_packages import AccountPackages, EMPTY
from easel.generation_contract import (
    contract_summary,
    evaluate_contract,
    file_artifacts,
    freeze_contract,
    load_skill,
    package_readiness,
    render_contract,
    validate_rules,
)
from easel.operating_accounts import AccountDirectory

REVIEW = dict(kind="review", value="逐句核对价格与原始报价单", rework="标出差异并交编辑更正价格后复审")
TEXT = [dict(kind="length", min=8, max=300), REVIEW]


def test_account_candidate_preview_activation_and_inheritance(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    accounts = [
        directory.command(str(uuid4()), dict(action="create", displayName=name, platform="x"), {"x"})[
            "accountId"
        ]
        for name in ("甲", "乙")
    ]
    api = FastAPI()
    api.include_router(operating_accounts_api.routes(directory, lambda: {}))
    client = TestClient(api)
    url = f"/api/operating-accounts/{accounts[0]}"
    assert client.post(url + "/select").is_success
    url += "/package"
    preview = url + "/requirements-preview"
    assert (
        client.post(preview.replace(accounts[0], accounts[1]), json={"requirements": TEXT}).status_code
        == 403
    )
    assert client.post(preview, json={"requirements": [{"kind": "length", "min": True}]}).status_code == 422
    assert client.post(preview, json={"requirements": TEXT}).json()["readiness"]["ready"]
    assert client.get(url).json()["revision"] == 0

    def save(action, revision, **extra):
        data = dict(action=action, revision=revision, commandId=str(uuid4()), **extra)
        response = client.post(url, json=data)
        assert client.post(url, json=data).json() == response.json()
        return response

    fields = {**EMPTY, "rules": "私有示例第一版"}
    assert save("candidate", 0, fields=fields).json()["version"] == 1
    assert save("activate", 1, version=1).status_code == 422
    assert client.get(url).json()["active"] == 0
    assert save("candidate", 1, parent=1, fields=fields, requirements=TEXT).json()["version"] == 2
    assert save("activate", 2, version=2).is_success
    store = AccountPackages(directory)
    old = freeze_contract(**store.generation_context(accounts[0]))
    assert old["bindingGeneration"] == 0 and old["packageVersion"] == 2
    assert save("candidate", 3, parent=2, fields=EMPTY).json()["version"] == 3
    assert save("activate", 4, version=3).is_success
    assert store.pin(accounts[0])["requirements"] == TEXT
    assert save("candidate", 5, parent=3, fields=EMPTY, requirements=[]).json()["version"] == 4
    assert save("activate", 6, version=4).status_code == 422
    assert store.pin(accounts[0])["version"] == 3
    wrong = freeze_contract(
        account_id=accounts[1], binding_generation=0, platform="x", package=store.pin(accounts[0], 2)
    )
    assert wrong["inputs"]["package"] == "missing" and "私有示例" not in render_contract(wrong)
    assert (
        freeze_contract(**AccountPackages(AccountDirectory(tmp_path)).generation_context(accounts[0], 2))
        == old
    )
    assert "私有示例" in render_contract(old)
    assert "私有示例" not in json.dumps(contract_summary(old), ensure_ascii=False)


@pytest.mark.parametrize(
    "rules",
    [
        [],
        [REVIEW],
        [dict(kind="required", value="你好"), REVIEW],
        [dict(kind="length", min=1), REVIEW],
        [dict(kind="videos", min=0), REVIEW],
        [dict(kind="audio", min=2, platform="y"), REVIEW],
        [dict(kind="images", min=1, mode="reference"), REVIEW],
        [
            dict(kind="images", min=1, role="body"),
            dict(kind="images", min=1, role="cover"),
            dict(kind="images", max=1),
            REVIEW,
        ],
        [dict(kind="placements", min=1), dict(kind="images", max=0), REVIEW],
        [dict(kind="images", min=1), dict(REVIEW, rework="再改")],
        [dict(kind="length", min=100), dict(kind="length", max=99), REVIEW],
        [*TEXT, dict(kind="required", value="保证有效"), dict(kind="forbidden", value="有效")],
    ],
)
def test_insufficient_package_does_not_activate(rules):
    assert not package_readiness(validate_rules(rules), "x")["ready"]


@pytest.mark.parametrize(
    "bad",
    [
        dict(kind="length", min=1, max=0),
        dict(kind="images", min=-1),
        dict(kind="file", value="../media.png"),
        dict(kind="length", metric="bad", min=2),
        dict(kind="placements", evidence=["maybe"], min=1),
        dict(kind="summary", value="fake"),
        dict(kind="review", value="核对", source="伪造系统来源"),
        dict(kind="unknown"),
    ],
)
def test_malformed_declaration_rejected(bad):
    with pytest.raises(ValueError):
        validate_rules([bad])


def test_freeze_complete_skill_scope_and_recover(tmp_path):
    folder = tmp_path / "column"
    (folder / "references").mkdir(parents=True)
    (folder / "SKILL.md").write_text("示例稿 1234 字，见 references/check.md")
    ref = folder / "references/check.md"
    ref.write_text('材料原文\n```generation-requirements\n[{"kind":"length","max":7}]\n```')
    c = freeze_contract(
        skills=[load_skill(folder)],
        requirements=TEXT,
        request="私有要求",
        workflow={"version": 77},
        preferences={"tone": "私有偏好"},
    )
    assert c["conflicts"] and c["inputs"]["skills"] == "loaded"
    ref.unlink()
    snapshot = json.loads(json.dumps(c))
    assert "材料原文" in render_contract(snapshot) and "私有要求" not in render_contract(
        snapshot, include_request=False
    )
    assert "私有" not in json.dumps(contract_summary(c), ensure_ascii=False)
    assert sum(r["kind"] == "length" for r in c["requirements"]) == 2
    assert evaluate_contract(c, body="1234")["status"] == "blocked"
    missing = freeze_contract(skills=[load_skill(folder)])
    assert missing["inputs"]["skills"] == "missing" and missing["gaps"]
    assert evaluate_contract(missing)["status"] == "blocked"
    assert evaluate_contract(freeze_contract())["status"] == "unconfigured"
    assert (
        evaluate_contract(freeze_contract(account_id="a", platform="x", binding_generation=1))["status"]
        == "blocked"
    )
    snapshot["requirements"] = []
    assert evaluate_contract(snapshot)["status"] == "blocked"
    with pytest.raises(ValueError):
        render_contract(snapshot)


def _png(color):
    buf = BytesIO()
    Image.new("RGB", (20, 20), color).save(buf, "PNG")
    return buf.getvalue()


def _publication():
    rules = [
        dict(kind="length", metric="visible", min=4, max=4),
        dict(kind="images", min=1, role="body"),
        dict(kind="role", value="cover"),
        dict(kind="placements", role="body", min=1, evidence=["source", "caption", "license"]),
        dict(kind="file", value="evidence.json"),
        dict(kind="sources", min=1),
        dict(kind="summary"),
        dict(kind="forbidden", value="不实报价"),
        dict(kind="required", value="新价"),
    ]
    data = dict(
        body="# 标题\n\n**今日**，新价！\n\n图注：不算\n\n#价格#\n\n## 来源\n\n价目表 · https://example.org",
        title="标题",
        summary="一张新价目表",
        sources=["https://example.org"],
        placements=[
            dict(
                name="chart.png",
                position=2,
                source="https://example.org",
                license="作者授权自用",
                caption="两次报价对照",
            )
        ],
        artifacts=[
            dict(role="cover", name="cover.png", content=_png("blue")),
            dict(role="body", name="chart.png", content=_png("red")),
            dict(name="evidence.json", content=b'{"price":20}'),
        ],
    )
    return freeze_contract(requirements=rules), data


def test_actual_body_and_verified_assets_no_hard_exceptions():
    contract, data = _publication()
    good = evaluate_contract(contract, **data)
    assert good["status"] == "passed" and good["counts"]["visible"] == 4
    for change in [
        {"summary": "待补"},
        {"sources": ["无来源"]},
        {"body": "新价"},
        {"title": "不实报价"},
        {"placements": [dict(data["placements"][0], position=99)]},
        {"placements": [dict(data["placements"][0], license="")]},
        {"placements": [dict(data["placements"][0], source="无")]},
        {"placements": [dict(data["placements"][0], caption="待补")]},
        {"artifacts": data["artifacts"][:2]},
        {
            "artifacts": [
                data["artifacts"][0],
                dict(data["artifacts"][1], content=b"fake"),
                data["artifacts"][2],
            ]
        },
        {
            "artifacts": [
                data["artifacts"][0],
                dict(data["artifacts"][1], content=_png("blue")),
                data["artifacts"][2],
            ]
        },
    ]:
        changed = {**data, **change}
        bad = evaluate_contract(contract, **changed)
        assert bad["status"] == "blocked" and bad["digest"] != good["digest"]
        review = dict(
            actor="审校",
            digest=bad["digest"],
            evidence="编辑核对过原始报价单",
            exceptions={r["id"]: "依据独立复核记录" for r in bad["checks"]},
        )
        assert evaluate_contract(contract, **changed, review=review)["status"] == "blocked"


def test_each_semantic_item_needs_fresh_distinct_evidence():
    contract = freeze_contract(
        request="核对报价",
        requirements=[
            REVIEW,
            dict(kind="length", min=50, mode="reference"),
        ],
    )
    args = dict(body="今日价目表", revision=3)
    report = evaluate_contract(contract, **args)
    assert report["status"] == "review"
    quality, brief, length = [r["id"] for r in report["checks"]]
    review = dict(
        actor="编辑甲",
        digest=report["digest"],
        evidence="核对十二月报价表",
        verdicts={quality: "pass", brief: "pass", length: "accept_deviation"},
        findings={quality: "对照实拍原图核准零售价", brief: "每种型号均附报价"},
        exceptions={length: "本版只供标签栏展示，表格另附"},
    )
    assert evaluate_contract(contract, **args, review=review)["status"] == "passed"
    for invalid in [
        {"exceptions": {}},
        {"findings": {}},
        {"evidence": "审核通过"},
        {"evidence": "给自己打100分"},
        {"actor": "模型"},
        {"findings": {quality: "核对了原件", brief: "核对了原件。"}},
        {"findings": {quality: "很好", brief: "符合要求"}},
    ]:
        assert evaluate_contract(contract, **args, review={**review, **invalid})["status"] == "review"
    assert evaluate_contract(contract, body=args["body"], revision=4, review=review)["status"] == "review"


def test_bad_file_and_symlink_do_not_count(tmp_path):
    folder = tmp_path / "outputs"
    folder.mkdir()
    (tmp_path / "other.png").write_bytes(_png("red"))
    (folder / "link.png").symlink_to(tmp_path / "other.png")
    c = freeze_contract(requirements=[dict(kind="images", min=1)])
    report = evaluate_contract(
        c, artifacts=file_artifacts(folder, ["../other.png", "link.png", "missing.png"])
    )
    assert report["status"] == "blocked" and report["counts"]["images"] == 0


@pytest.mark.skipif(not all(shutil.which(x) for x in ("ffmpeg", "ffprobe")), reason="媒体工具未安装")
def test_audio_video_track_role_and_duplicate_bytes(tmp_path):
    for kind, name, source in [
        ("audio", "sound.wav", "sine=frequency=340"),
        ("videos", "clip.mp4", "color=s=64x64"),
    ]:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-t", "0.4", str(tmp_path / name)],
            check=True,
        )
        rule = dict(kind=kind, min=1, max=1, role="main")
        assert package_readiness([rule, REVIEW], "x")["ready"]
        c = freeze_contract(requirements=[rule])
        (artifact,) = file_artifacts(tmp_path, [name])
        assert evaluate_contract(c, artifacts=[artifact])["status"] == "blocked"
        main = dict(artifact, role="main")
        assert (
            evaluate_contract(c, artifacts=[main, dict(main, name="copy" + Path(name).suffix)])["status"]
            == "passed"
        )
        assert evaluate_contract(c, artifacts=[dict(main, content=b"fake")])["status"] == "blocked"


def test_same_name_assets_must_match_actual_paths_and_prose(tmp_path):
    for dirname, color in [("front", "black"), ("back", "white")]:
        (tmp_path / dirname).mkdir()
        (tmp_path / dirname / "item.png").write_bytes(_png(color))
    files = list(file_artifacts(tmp_path, ["front/item.png", "back/item.png"]))
    for item in files:
        item["role"] = "body"
    c = freeze_contract(requirements=[dict(kind="placements", min=1, role="body", evidence=["source"])])
    body = "第一段\n\n第二段\n\n## 来源\n\n现场记录 · https://example.org"
    p = dict(name="item.png", source={"id": str(uuid4())}, position=1)
    front, back = dict(p, path=files[0]["path"]), dict(p, path=files[1]["path"], position=2)

    def run(*positions):
        return evaluate_contract(c, body=body, artifacts=files, placements=positions)

    assert run(front, back)["status"] == "passed"
    assert run(p, p)["counts"]["placements"] == 0
    for other in [
        front,
        dict(back, position=4),
        dict(back, source={"id": "随意填写"}),
        dict(back, path="absent/item.png"),
    ]:
        assert run(front, other)["status"] == "blocked"
    assert run(front)["status"] == "blocked"
    assert "front/" not in json.dumps(run(front, back))


@pytest.mark.parametrize(
    "placeholder", ["待处理", "无适用", "暂无图片", "不适用", "占位符", "待补充。", "未授权"]
)
def test_placeholders_are_not_evidence(placeholder):
    contract, data = _publication()
    data["placements"][0]["license"] = placeholder
    assert evaluate_contract(contract, **data)["status"] == "blocked"


def test_adopted_package_standard_is_reviewed_once_with_both_origins():
    rules = [*TEXT, {"kind": "placements", "min": 1, "evidence": ["caption", "license"]}]
    snippets = [dict(REVIEW), dict(TEXT[0], platform="x"), dict(rules[2], evidence=["license", "caption"])]
    inputs = dict(
        account_id="test",
        binding_generation=2,
        platform="x",
        package={"version": 7, "fields": {}, "requirements": rules},
    )
    original = freeze_contract(**inputs)
    combined = freeze_contract(
        **inputs,
        skills=[
            {"name": "writer", "files": {"SKILL.md": "文章任务", "generation.json": json.dumps(snippets)}},
            {"name": "editor", "files": {"SKILL.md": "独立审校", "generation.json": json.dumps([REVIEW])}},
        ],
    )
    checks = combined["requirements"]
    assert len(checks) == 5  # Three declarations plus one semantic check per skill.
    assert [r["id"] for r in checks[:3]] == [r["id"] for r in original["requirements"]]
    assert checks[1]["source"] == "账号包 v7、技能 writer/generation.json、技能 editor/generation.json"
    assert checks[3]["source"] == "技能 writer" and checks[4]["source"] == "技能 editor"
    assert combined["digest"] != original["digest"]


@pytest.mark.parametrize("text", [
    "商店公开页信息局部引用，说明发售计划，外发前复核。",
    "公开原始页面局部引述，仅用于说明该段事实并注明来源，外发前编辑复核",
    "仅用于说明该段事实并注明出处",
    "用于说明发售日，本次使用尚未取得授权",
    "作者授权，外发前仍需编辑复核",
    "作者撤回了本稿使用许可，仅用于说明",
    "作者授权了其他用途，但本次转载未授权",
    "经作者许可，仅供内部参考",
    "原图授权已取消，用于说明现场情况",
])
def test_current_use_must_have_a_basis(text):
    contract, data = _publication()
    data["placements"][0].update(license=text)
    result = evaluate_contract(contract, **data)
    check = next(c for c in result["checks"] if c["kind"] == "placements")
    assert check["status"] == "blocked"
    assert check["imageIssues"] == [{"number": 1, "fields": ["license"]}]
    assert "已定位 1 张" in check["message"] and "许可依据" in check["message"]


@pytest.mark.parametrize("text", [
    "作者授权本稿刊发，其他用途需另行授权",
    "作者授权本篇使用，未经作者授权不得转载",
    "本稿原创，其他平台授权待确认",
    "作者授权本稿刊发，其他用途需另行复核",
    "摄影师许可本文刊发，商用另需书面许可",
])
def test_downstream_restriction_does_not_reject_current_use(text):
    contract, data = _publication()
    data["placements"][0].update(license=text)
    assert evaluate_contract(contract, **data)["status"] == "passed"


def test_image_issues_follow_editor_order_and_keep_the_rule_mode():
    _, data = _publication()
    rule = dict(kind="placements", min=1, role="body", evidence=["source", "license", "caption"], mode="reference")
    contract = freeze_contract(requirements=[rule])
    data["artifacts"].append(dict(role="body", name="other.png", content=_png("green")))
    first = data["placements"][0]
    data["placements"].insert(0, dict(first, name="other.png", source="", caption="", position=0))
    first.update(revoked=True)
    result = evaluate_contract(contract, **data)
    check = result["checks"][0]
    assert result["status"] == check["status"] == "review"
    assert result["counts"]["placements"] == 1 and check["actual"] == 0
    assert check["imageIssues"] == [
        {"number": 1, "fields": ["license"]},
        {"number": 2, "fields": ["position", "source", "caption"]},
    ]
    assert "正文图 1" in check["message"] and "正文图 2" in check["message"]
    assert not any(word in check["message"] for word in ("body", "png", "http", "sha256"))
    first.pop("revoked")
    data["placements"][0].update(dict(first, name="other.png"))
    fixed = evaluate_contract(contract, **data)
    assert fixed["status"] == "passed" and fixed["digest"] != result["digest"]
    assert "imageIssues" not in fixed["checks"][0]


def test_reuse_or_replacement_does_not_inherit_another_credit():
    from hashlib import sha256

    contract, data = _publication()
    photo = data["artifacts"][1]
    first = data["placements"][0]
    first["sha256"] = sha256(photo["content"]).hexdigest()
    data["placements"].append(dict(first, licenseStatus="revoked"))
    check = next(c for c in evaluate_contract(contract, **data)["checks"] if c["kind"] == "placements")
    assert check["imageIssues"] == [{"number": 1, "fields": ["license"]}]
    assert check["actual"] == 0 and check["status"] == "blocked"
    data["placements"].pop()
    photo["content"] = _png("purple")
    check = next(c for c in evaluate_contract(contract, **data)["checks"] if c["kind"] == "placements")
    assert check["imageIssues"] == [{"number": 1, "fields": ["source", "caption", "license"]}]
    assert check["status"] == "blocked"


def test_incomplete_editorial_image_keeps_location_without_entering_preview(tmp_path, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from easel import editorial_flow_delivery as delivery, editorial_flow_requirements as rules

    contract = freeze_contract(requirements=[
        dict(kind="placements", min=1, role="body", evidence=["source", "caption", "license"]),
    ])
    photo = _png("blue")
    (tmp_path / "photo.png").write_bytes(photo)
    credit = dict(role="body", sha256=sha256(photo).hexdigest(), purpose="illustration",
                  source="手工原创 · 记者", after=1, caption="展馆入口朝向广场", license="外发前复核")
    monkeypatch.setattr(rules, "frozen", lambda *_: contract)
    monkeypatch.setattr(rules, "strict", lambda _: True)
    monkeypatch.setattr(delivery, "_media", lambda *args, **kwargs: (["photo.png"], [credit], []))

    def check():
        return rules.check({"app": SimpleNamespace(OUTPUTS_DIR=tmp_path)}, {"generationProfile": {}},
                           {"sources": []}, {"paragraphs": ["展馆入口位于广场西侧。"]})

    returned = check()
    assert not returned["verifiedImages"]
    report = returned["generationReport"]
    assert report["status"] == "blocked" and report["counts"]["placements"] == 1
    assert report["checks"][0]["imageIssues"] == [{"number": 1, "fields": ["license"]}]
    credit["license"] = "本稿原创插图"
    corrected = check()
    assert len(corrected["verifiedImages"]) == 1 and corrected["generationReport"]["status"] == "passed"


def test_cover_reused_in_body_is_identified_by_editor_number():
    contract, data = _publication()
    data["artifacts"][1]["content"] = data["artifacts"][0]["content"]
    report = evaluate_contract(contract, **data)
    issue = next(c for c in report["checks"] if c["kind"] == "artifact")
    assert issue["status"] == "blocked"
    assert "正文图 1 与封面重复" in issue["message"] and "chart.png" not in issue["message"]
