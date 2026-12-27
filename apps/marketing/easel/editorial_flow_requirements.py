"""Column releases and immutable private editorial contracts."""

from __future__ import annotations

from hashlib import sha256
import json
import re

from . import editorial_flow_runtime as runtime
from . import editorial_profiles as registry
from .account_packages import AccountPackages
from .generation_contract import _digest, _valid, contract_summary, evaluate_contract, freeze_contract
from .manuscript_assessment import image_source, public_url
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json

_CHANGED = "采编插件或技能版本变化，请核对新旧要求后重新启用流程，或恢复原版安装"
_BROKEN = "原轮采编要求或归属变化，请恢复原始快照"


def installed(method):
    return registry.load_skills(registry.profile(method))


def release(method, *, selected=None, skills=None):
    selected = selected or registry.profile(method)
    runtime.require(selected["id"] == method, "请核对采编插件")
    if skills is None:
        skills = registry.load_skills(selected)
    return dict(
        version=selected["version"],
        profileDigest=runtime.digest({k: v for k, v in selected.items() if k != "order"}),
        skills={s["name"]: runtime.digest(s["files"]) for s in skills},
    )


def _selection(config):
    key = config.get("profileId") or config["method"]
    selected = registry.profile(key)
    runtime.require(
        selected["adapter"] == config["method"]
        and selected["platform"] == "wechat-oa"
        and selected["format"] == "article",
        "请选择适用于本流程和公众号图文的采编插件",
    )
    skills = registry.load_skills(selected)
    return release(key, selected=selected, skills=skills), skills


def pin(config):
    release_info, skills = _selection(config)
    declared = freeze_contract(platform="wechat-oa", skills=skills)
    runtime.require(not declared["gaps"] and not declared["conflicts"], "本机技能声明缺失或冲突")
    config["generationProfile"] = release_info
    return skills


def verify(config):
    try:
        actual, skills = _selection(config)
    except (ValueError, OSError):
        raise ValueError(_CHANGED) from None
    if "profileId" not in config and "profileDigest" not in config["generationProfile"]:
        actual.pop("profileDigest")
    runtime.require(config["generationProfile"] == actual, _CHANGED)
    return skills


def strict(config):
    return config.get("method") == "article" and bool(config.get("generationProfile"))


def _limits(contract, *, sources=False):
    fields = ("kind", "mode", "min", "max", "role", "metric", "evidence")
    if sources:
        fields += ("source", "platform")
    return [
        {k: r[k] for k in fields if k in r}
        for r in contract["requirements"]
        if r["kind"] in ("length", "images", "placements", "sources", "summary", "audio", "videos")
    ]


def sample(service, account, method):
    """Project only installed declarations suitable for filling in a candidate account package."""
    from .skills_flow.graph import require

    require(account, "请选择当前经营账号与栏目", 403)
    generation = service.account(account)
    selected = registry.profiles().get(method)
    require(selected, "请选择当前经营账号与栏目", 403)
    current = AccountPackages(service.accounts).generation_context(account)
    require(
        current["platform"] == selected["platform"] and current["binding_generation"] == generation,
        "请在已选择的对应经营账号中加载采编要求",
        403,
    )
    skills = registry.load_skills(selected)
    contract = freeze_contract(platform=current["platform"], skills=skills)
    require(not contract["gaps"] and not contract["conflicts"], "本机技能声明缺失或冲突", 409)
    declarations = [
        {k: v for k, v in rule.items() if k not in ("source", "id")}
        for rule in contract["requirements"]
        if rule["source"].endswith(("/SKILL.md", "/generation.json"))
    ]
    package = current["package"]
    merged = freeze_contract(**current, skills=skills)
    return dict(
        **release(method, selected=selected, skills=skills),
        method=method,
        name=selected["name"],
        adapter=selected["adapter"],
        accountId=account,
        requirements=declarations,
        effectiveRequirements=_limits(merged, sources=True),
        activeVersion=package["version"],
        readiness=package["readiness"],
        conflicts=[
            *merged["gaps"],
            *(
                "账号包与技能的必含和禁用要求冲突" if "必含「" in issue else issue
                for issue in merged["conflicts"]
            ),
        ],
    )


def _build(ctx, config, version=None):
    skills = verify(config)
    if ctx["accountId"]:
        context = AccountPackages(ctx["app"].OPERATING_ACCOUNTS).generation_context(ctx["accountId"], version)
    else:
        runtime.require(config["method"] == "brief", "请先选择采编经营账号")
        context = dict(platform="wechat-oa", binding_generation=ctx["bindingGeneration"])
    runtime.require(
        context["binding_generation"] == ctx["bindingGeneration"],
        "请核对本轮账号绑定",
    )
    workflow = dict(
        runtime.owner(ctx),
        version=ctx["version"],
        archive=config["snapshot"],
        packageReadiness=context.get("package", {}).get("readiness"),
        method=config["method"],
        profileId=config.get("profileId") or config["method"],
        release=config["generationProfile"],
        preferenceRevision=config["preferenceRevision"],
    )
    if "flowDigest" in ctx:
        workflow.update(
            runId=ctx["runId"],
            flowDigest=ctx["flowDigest"],
            nodeId=ctx["nodeId"],
        )
    elif not ctx.get("trial"):
        workflow["runId"] = ctx["runId"]
    return freeze_contract(**context, workflow=workflow, skills=skills)


def admit(app, run):
    """Capture account package and skill bytes before the first step, including nested flows."""

    from .skills_flow.graph import require

    def capture(snapshot):
        # An independent review can run on another account's own package. Only delivery
        # targets the adapter's platform and must not cross account/platform boundaries.
        delivers = any(item["kind"] == "editorial.deliver" for item in snapshot["nodes"].values())
        for node, pin in snapshot["nodes"].items():
            if "subflow" in pin:
                capture(pin["subflow"])
            if pin["kind"] != "editorial.collect" or "generationProfile" not in pin["config"]:
                continue
            ctx = dict(
                runtime.owner(run),
                app=app,
                runId=run["id"],
                nodeId=node,
                flowId=snapshot["flowId"],
                flowDigest=snapshot["digest"],
                version=snapshot["version"],
            )
            contract = _build(ctx, pin["config"])
            require(not delivers or contract["platform"] == "wechat-oa", "请先选择交稿公众号", 403)
            identity = contract["digest"]
            write_json(runtime._run_home(ctx) / ("admission-" + identity + ".json"), contract)
            run.setdefault("editorialAdmissions", {}).setdefault(snapshot["digest"], {})[node] = identity

    capture(run["snapshot"])


def _read(ctx, prefix, identity):
    runtime.require(isinstance(identity, str) and re.fullmatch("[a-f0-9]{64}", identity), _BROKEN)
    path = runtime._run_home(ctx) / (prefix + identity + ".json")
    runtime.require(path.is_file() and not path.is_symlink(), _BROKEN)
    try:
        data = read_json(path)
        runtime.require(data.get("digest") == identity and _valid(data), _BROKEN)
    except (HarnessError, RecursionError, ValueError):
        raise ValueError(_BROKEN) from None
    return data


def verify_run(app, run):
    """Validate the original collector output before consuming a wait or retry."""
    from .skills_flow.graph import require

    def check(snapshot):
        for node, pin in snapshot["nodes"].items():
            if "subflow" in pin:
                check(pin["subflow"])
            if pin["kind"] != "editorial.collect" or "generationProfile" not in pin["config"]:
                continue
            ctx = dict(
                runtime.owner(run),
                app=app,
                runId=run["id"],
                trial=run["trial"],
                flowId=snapshot["flowId"],
                version=snapshot["version"],
            )
            expected = run.get("editorialAdmissions", {}).get(snapshot["digest"], {}).get(node)
            collected = False
            for step in run["steps"]:
                if (step["flowId"], step["version"], step["nodeId"], step["status"]) != (
                    ctx["flowId"],
                    ctx["version"],
                    node,
                    "completed",
                ):
                    continue
                collected = True
                config = step["output"]["editorial"]["config"]
                require(
                    config["generationProfile"] == pin["config"]["generationProfile"]
                    and config.get("admissionDigest") == expected
                    and config["method"] == pin["config"]["method"]
                    and config["snapshot"] == pin["config"]["snapshot"],
                    _BROKEN,
                    409,
                )
                frozen(ctx, config)
            if not collected:
                _read(ctx, "admission-", expected)

    try:
        check(run["snapshot"])
    except (KeyError, TypeError, AttributeError, ValueError, OSError):
        require(False, _BROKEN, 409)


def begin(ctx, config):
    """Resolve the archive's preference head at collection without reopening installed skills."""
    if "admissionDigest" in ctx:
        config["admissionDigest"] = ctx["admissionDigest"]
        contract = _read(ctx, "admission-", ctx["admissionDigest"])
        workflow = contract["workflow"]
        runtime.require(
            workflow["flowDigest"] == ctx["flowDigest"]
            and workflow["nodeId"] == ctx["nodeId"]
            and workflow["runId"] == ctx["runId"]
            and workflow["release"] == config["generationProfile"],
            _BROKEN,
        )
        workflow.update(
            preferenceRevision=config["preferenceRevision"], admissionDigest=ctx["admissionDigest"]
        )
        contract.pop("digest")
        contract["digest"] = _digest(contract)
    else:
        # Direct callers without a run transaction have no earlier admission boundary.
        runtime.require("nodeId" not in ctx, "原轮未保存采编要求，请重新启用流程并新建运行")
        contract = _build(ctx, config)
    config.update(contractDigest=contract["digest"], packageVersion=contract["packageVersion"])
    if strict(config) and config.get("mode") == "full":
        status = contract["workflow"]["packageReadiness"]
        config["preflight"] = [*status["issues"], *contract["gaps"], *contract["conflicts"]]
    if not ctx["trial"] or "admissionDigest" in config:
        path = runtime._run_home(ctx) / ("contract-" + contract["digest"] + ".json")
        if path.exists():
            _read(ctx, "contract-", contract["digest"])
        else:
            write_json(path, contract)
    return contract


def frozen(ctx, config):
    identity = config.get("contractDigest")
    if ctx["trial"] and "admissionDigest" not in config and "nodeId" not in ctx:
        contract = _build(ctx, config, config["packageVersion"])
    else:
        contract = _read(ctx, "contract-", identity)
    workflow = contract["workflow"]
    release = config["generationProfile"]
    runtime.require(
        contract["digest"] == identity
        and workflow["release"] == release
        and workflow["archive"] == config["snapshot"]
        and workflow["method"] == config["method"]
        and workflow["preferenceRevision"] == config["preferenceRevision"]
        and contract["accountId"] == ctx["accountId"]
        and contract["bindingGeneration"] == ctx["bindingGeneration"]
        and contract["packageVersion"] == config["packageVersion"]
        and all(workflow[k] == v for k, v in runtime.owner(ctx).items())
        and workflow["version"] == ctx["version"]
        and workflow.get("admissionDigest") == config.get("admissionDigest")
        and ("runId" not in workflow or workflow["runId"] == ctx["runId"])
        and workflow.get("profileId", config["method"]) == (config.get("profileId") or config["method"]),
        _BROKEN,
    )
    files = {s["name"]: s for s in contract["skills"]}
    runtime.require(
        bool(release["skills"])
        and all(
            name in files
            and not files[name]["missing"]
            and runtime.digest(files[name]["files"]) == expected
            and _digest(files[name]["files"]) == files[name]["digest"]
            for name, expected in release["skills"].items()
        ),
        _BROKEN,
    )
    return contract


def instructions(ctx, config, nodes, evidence):
    contract = frozen(ctx, config)
    rows = []
    for skill in contract["skills"]:
        name = skill["name"]
        if name not in contract["workflow"]["release"]["skills"]:
            continue
        rows.append(skill["files"]["SKILL.md"].split("```generation-requirements", 1)[0])
        if evidence is not None:
            evidence[f"skills/editorial/{name}/SKILL.md"] = skill["digest"]
    if evidence is not None:
        evidence["generationContract"] = contract["digest"]
    # Only structured production limits may leave the device. Keep account text and IDs private.
    counts = _limits(contract)
    if "admissionDigest" not in config:
        # Replay old prompt bytes exactly for recovery of a saved provider operation.
        counts = [{k: v for k, v in item.items() if k != "mode"} for item in counts if item["mode"] == "hard"]
    return "\n".join(rows) + "\n本轮固定交付要求 " + json.dumps(counts, ensure_ascii=False)


def cited(story, draft):
    refs = [draft.get("titleRefs"), *(draft.get("refs") if isinstance(draft.get("refs"), list) else [])]
    unique = {}
    for indices in refs:
        for i in indices if isinstance(indices, list) else []:
            if type(i) is not int or not 0 <= i < len(story["sources"]):
                continue
            src = story["sources"][i]
            link = src.get("url", "")
            if isinstance(link, str) and public_url(link):
                label = str(src.get("author") or src.get("title") or "").splitlines()
                if label and label[0].strip():
                    unique.setdefault(link, label[0].strip())
    return unique


def article(story, draft, config):
    body = "\n\n".join(draft["paragraphs"])
    if links := cited(story, draft):
        body += "\n\n## 来源\n\n" + "\n".join(label + " · " + link for link, label in links.items())
    return body


def evidence(draft, credits):
    artifacts = []
    visual = draft.get("visual_review")
    from .generation_evidence import valid_visual_reason

    if isinstance(visual, dict) and valid_visual_reason(visual.get("reason")):
        bodies = [r for r in credits if r["role"] == "body"]
        kinds = {"evidence": "source", "illustration": "illustration", "chart": "chart"}
        if (
            any(kinds.get(r.get("purpose")) == visual.get("kind") for r in bodies)
            and visual.get("kind") in kinds.values()
            and all(
                r.get("purpose") in kinds
                and isinstance(r.get("sha256"), str)
                and re.fullmatch(r"[a-f0-9]{64}", r["sha256"])
                for r in bodies
            )
        ):
            artifacts.append(
                dict(
                    name="visual_review.json",
                    role="review",
                    content=json.dumps(
                        dict(
                            kind=visual["kind"],
                            reason=visual["reason"],
                            originals=[r["sha256"] for r in bodies],
                        ),
                        ensure_ascii=False,
                    ),
                )
            )
    return artifacts


def check(ctx, config, story, draft, review=None):
    if "generationProfile" not in config:
        return {}
    from .editorial_flow_delivery import _media
    from .generation_contract import file_artifacts
    from .generation_evidence import valid_image_source, valid_caption, valid_license

    contract = frozen(ctx, config)
    artifacts, placements, credits, gaps, preview = [], [], [], [], []
    if strict(config) and story.get("chart") and "after" not in story["chart"]:
        gaps.append("请明确选择图表应放在哪一段后")
    try:
        paths, credits, pending = _media(ctx, story, draft, inspect=True)
        files = list(file_artifacts(ctx["app"].OUTPUTS_DIR, paths))
        number = 0
        for path, data, meta in zip(paths, files, credits, strict=True):
            if "content" in meta:
                data["content"] = meta.pop("content")
            runtime.require(sha256(data["content"]).hexdigest() == meta["sha256"], "图片与核验时不一致")
            artifacts.append({**data, "role": meta["role"]})
            if meta["role"] == "body":
                number += 1
                after = meta.get("after")
                if type(after) is not int or not 1 <= after <= len(draft.get("paragraphs", [])):
                    gaps.append(f"正文图 {number} 请选择正文段落作为图位")
                    after = 0
                credit = image_source(meta.get("source"), meta["sha256"])
                placement = dict(
                    name=data["name"],
                    path=path,
                    position=after,
                    caption=meta.get("caption", ""),
                    source=credit,
                    license=meta.get("license", ""),
                )
                placements.append(placement)
                # Keep the position for diagnostics, never preview incomplete credits.
                if not after:
                    continue
                if strict(config):
                    missing = []
                    if not valid_image_source(credit, meta["sha256"]):
                        missing.append("来源")
                    if not valid_caption(meta.get("caption")):
                        missing.append("图注")
                    if not valid_license(meta.get("license")):
                        missing.append("许可说明")
                    if missing:
                        gaps.append(f"正文图 {number} 请核对" + "、".join(missing))
                        continue
                preview.append(
                    dict(
                        {k: v for k, v in placement.items() if k != "path"},
                        sha256=meta["sha256"],
                        purpose=meta["purpose"],
                    )
                )
        if strict(config) and any(r.get("role") == "body" for r in pending):
            gaps.append("正文配图原操作待核对")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        gaps.append(str(error) if isinstance(error, ValueError) else "请重新核对图片原件及授权")
    for data in evidence(draft, credits):
        artifacts.append({**data, "content": data["content"].encode()})
    report = evaluate_contract(
        contract,
        title=draft.get("title", ""),
        body=article(story, draft, config),
        summary=draft.get("summary", "") if isinstance(draft.get("summary"), str) else "",
        artifacts=artifacts,
        sources=list(cited(story, draft)),
        placements=placements,
        review=review,
        revision=runtime.digest([story, draft]),
    )
    if strict(config) and config.get("preflight"):
        report["status"] = "blocked"
        report["checks"].extend(
            dict(
                id=runtime.digest(message)[:16],
                kind="missing",
                source="本轮账号包",
                status="blocked",
                message=message,
            )
            for message in config["preflight"]
        )
    if gaps:
        report["status"] = "blocked"
        report["checks"].extend(
            dict(
                id=runtime.digest(message)[:16],
                kind="artifact",
                source="正文配图",
                status="blocked",
                message=message,
            )
            for message in gaps
        )
    return dict(
        generationReport=report,
        generationContract=contract_summary(contract),
        verifiedImages=preview,
        sourceFooter=article(story, draft, config)[len("\n\n".join(draft["paragraphs"])) :].strip(),
    )


def _certificate(ctx, row):
    return runtime._run_home(ctx) / ("editor-" + row["reviewDigest"] + ".json")


def _editor_log(ctx, row):
    story = row["story"]
    key = runtime.digest([story["event"], story["evidence"]])
    return runtime._run_home(ctx) / ("review-history-" + key + ".json")


def _editor_history(ctx, row):
    records = read_json(_editor_log(ctx, row)).get("records", [])
    old = row["generationReport"].get("review") or read_json(_certificate(ctx, row)).get("report", {}).get(
        "review"
    )
    if old and not old.get("verdicts") and old not in records:
        records.insert(0, old)
    revision = len(row["history"])
    current = None
    for entry in records:
        if entry.get("verdicts") and entry.get("digest") == row["generationReport"]["digest"]:
            if entry["revision"] == revision or "rework" in entry["verdicts"].values():
                current = {key: value for key, value in entry.items() if key not in ("revision", "at")}
    return records, current


def editor_check(ctx, row, config, decision=None):
    """Run lock held by caller for writes. Keep the factual snapshot and model receipt immutable."""
    from .skills_flow.graph import require

    records, current = _editor_history(ctx, row)
    locked = current and "rework" in current["verdicts"].values()
    require(not locked or decision is None or decision == current, "本版已登记返工，请先修改并重新独审", 409)
    result = check(ctx, config, row["story"], row["draft"], current if decision is None else decision)
    require(
        result and result["generationReport"]["digest"] == row["generationReport"]["digest"],
        "本版内容、原件或许可有变化，请重新复审",
        409,
    )
    report = result["generationReport"]
    if decision is not None:
        require(
            report["status"] in ("review", "passed") and report["reviewState"] in ("accepted", "rework"),
            "请逐项选择结论并提交具体依据，返工意见须选择返工",
            409,
        )
        if current != report["review"]:
            records.append(dict(report["review"], revision=len(row["history"]), at=runtime.now()))
            write_json(_editor_log(ctx, row), dict(records=records))
    return dict(report, generationReviewHistory=records)


def certify(ctx, row, config, decision):
    from .skills_flow.graph import require

    _, current = _editor_history(ctx, row)
    require(
        decision and (not current or current == decision),
        "人工审校记录为空、已更新或要求返工，请核对本版审校记录",
        409,
    )
    actual = editor_check(ctx, row, config, decision)
    history = actual.pop("generationReviewHistory")
    require(
        actual["status"] == "passed" and actual["reviewState"] == "accepted",
        "请对照正文图片和稿末原链，逐项填写本版独立审校依据",
        409,
    )
    write_json(_certificate(ctx, row), dict(at=runtime.now(), report=actual, generationReviewHistory=history))


def handoff(ctx, row, config):
    if not config.get("generationProfile"):
        return None
    prior = read_json(_certificate(ctx, row)) if strict(config) else {}
    decision = prior.get("report", {}).get("review")
    actual = check(ctx, config, row["story"], row["draft"], decision)["generationReport"]
    runtime.require(
        row.get("generationReport", {}).get("digest") == actual["digest"] and actual["status"] != "blocked",
        "交稿内容或实物发生变化，请重新核对",
    )
    if strict(config):
        _, current = _editor_history(ctx, row)
        runtime.require(
            current == decision
            and actual.get("reviewState") == "accepted"
            and actual["status"] == "passed"
            and actual == prior.get("report"),
            "需要人工核对本版图文后再交稿",
        )
    return prior or None
