"""Freeze writing inputs and check the content revision actually being approved."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from easel import manuscript_assessment as assessment
from easel.manuscript_assessment import (
    _article_sources as _article_sources, _unbound_primary, _missing_primary,
    configured as configured, image_source as image_source, article_citations as article_citations,
    media_hashes as media_hashes, original_hashes as original_hashes,
    original_credits as original_credits, stored_document as stored_document,
)
from easel.generation_contract import (
    contract_summary,
    package_skills as package_skills,
    render_contract as render_contract,
    resolve_installed_skill as resolve_installed_skill,
    evaluate_contract as evaluate_contract,
    file_artifacts as file_artifacts,
    freeze_contract as freeze_contract,
)
from easel import manuscript_policy as policy
from easel.manuscript_drafts import InvalidContent
from easel.manuscript_policy import (
    _intake, _workflow_run, _frozen_intake as _frozen_intake,
    intake_profile as intake_profile, intake_snapshot as intake_snapshot, intake_source, needs_intake_revision,
)
from easel.manuscripts import Conflict
from easel.operating_accounts_api import selected_account
from easel.skill_preferences import read_preferences as read_preferences

_public_url = assessment.public_url
ROOT = Path(__file__).resolve().parents[1]
PRIVATE = {
    "generationContract",
    "generationReport",
    "generationReview",
    "generationEvidence",
    "generationDecisions",
    "generationRevision",
    "generationOrigin",
}


class GenerationReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    actor: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=4000)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    findings: dict[str, str] = Field(default_factory=dict, max_length=128)
    exceptions: dict[str, str] = Field(default_factory=dict, max_length=128)
    verdicts: dict[str, Literal["pass", "rework", "accept_deviation"]] = Field(
        default_factory=dict, max_length=128
    )


class GenerationCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)
    generationReview: GenerationReview | None = None


def visible(accounts, contract, request):
    account = contract.get("accountId")
    if not account:
        return True
    if not request or selected_account(accounts, request) != account:
        return False
    try:
        current = accounts.get(account)
        return (
            current["platform"] == contract["platform"]
            and current["bindingGeneration"] == contract["bindingGeneration"]
        )
    except HTTPException:
        return False


def review_history(row, report):
    """Only expose decisions on these exact bytes, owner, contract and revision."""
    if not report or not report.get("digest"):
        return []
    return [
        decision
        for decision in row.get("generationDecisions", [])
        if decision.get("digest") == report["digest"]
    ]


def current_report(row):
    """Project the same stored verdict for an authorized desk editor or delegated reader."""
    contract = row.get("generationContract") or {}
    report = row.get("generationReport")
    # Keep the historical decision private and unchanged. Never present a
    # legacy implicit sign-off as a current, explicit primary-skill check.
    if (
        report
        and _unbound_primary(row, contract)
        and not any(c["id"] == "unbound-primary" for c in report["checks"])
    ):
        report = {
            **report,
            "status": "blocked",
            "checks": [*report["checks"], _missing_primary()],
        }
    elif report and report.get("review") and not report["review"].get("verdicts"):
        report = {
            **report,
            "status": "blocked" if report["status"] == "blocked" else "review",
            "reviewState": "incomplete",
            "review": None,
            "checks": [
                {
                    **check,
                    "status": "review",
                    "message": "旧版未记录明确结论，请逐项复核",
                }
                if check["kind"] == "review" or check["status"] == "exception"
                else check
                for check in report["checks"]
            ],
        }
    return report


def project(row, accounts, request):
    public = {k: v for k, v in row.items() if k not in PRIVATE}
    contract = row.get("generationContract")
    if contract and visible(accounts, contract, request):
        report = current_report(row)
        public.update(
            generationContract=contract_summary(contract),
            generationReport=report,
            generationReviewHistory=review_history(row, report),
        )
    elif configured(contract):
        public["generationUnavailable"] = True
    return public


def writing_skill(data):
    """A stale selector on an original or style draft does not select a primary task."""
    if data.mode != "skill":
        return ""
    if not data.skill.strip():
        raise HTTPException(422, "请先选择本次使用的写作技能")
    return data.skill


def freeze(accounts, platform, account="", **options):
    """Keep the HTTP error contract at the adapter boundary."""
    try:
        return policy.freeze(accounts, platform, account, project=ROOT, **options)
    except InvalidContent as exc:
        raise HTTPException(422, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


def project_intake(web, item, request):
    """Compute missing requirements on detached copies only. Never backdate a signature."""
    directory = web.OPERATING_ACCOUNTS
    result = dict(item, variants=[])
    for saved in item["variants"]:
        row = saved
        try:
            if saved["status"] != "published" and needs_intake_revision(item, saved):
                row = dict(saved, generationNeedsRevision=True)
                owner = row.get("accountId", "")
                if not owner or request and selected_account(directory, request) == owner:
                    snapshot = intake_source(directory, item, row["platform"], row["format"],
                                             owner, saved.get("generationContract"))
                    if snapshot and visible(directory, snapshot, request):
                        row["generationContract"] = snapshot
                        reset(item, row, web.OUTPUTS_DIR)
                    else:
                        row["generationUnavailable"] = True
                else:
                    row["generationUnavailable"] = True
        except (HTTPException, Conflict, OSError, ValueError):
            row = dict(saved, generationNeedsRevision=True, generationUnavailable=True)
        result["variants"].append(row)
    return result


def creation_account(accounts, request, item, platform):
    """Only a manually authored original can inherit the explicitly selected account."""
    if not request or item.get("source") != "manual" or item.get("creationReceipt"):
        return ""
    account = selected_account(accounts, request)
    return account if account and accounts.get(account)["platform"] == platform else ""


def _with_source_policy(fn, *args, **kwargs):
    from web.manuscript_extensions import missing_cover
    try:
        return fn(*args, missing_cover=missing_cover, **kwargs)
    except assessment.InvalidLayout as exc:
        raise HTTPException(422, str(exc)) from exc


def retain_image_evidence(item, previous, fields):
    return _with_source_policy(assessment.retain_image_evidence, item, previous, fields)


def visual_evidence(item, row):
    return _with_source_policy(assessment.visual_evidence, item, row)


def assess(item, variant, outputs, *, review=None):
    return _with_source_policy(assessment.assess, item, variant, outputs, review=review)


def reset(item, row, outputs):
    return _with_source_policy(assessment.reset, item, row, outputs)


def check(api, item, row, request, review=None, *, enforce=False):
    if needs_intake_revision(item, row):
        raise Conflict("旧来稿缺少可核验的采编要求，请先保存平台稿修订，补齐交稿检查中的缺件并重新独审")
    contract = row.get("generationContract")
    if not contract:
        if review:
            raise HTTPException(409, "历史稿没有冻结的生成要求，无法补签规则")
        return {"generationContract": None, "generationReport": None}
    if contract.get("accountId") and not visible(
        api.web.OPERATING_ACCOUNTS, contract, request
    ):
        if configured(contract) or review:
            raise HTTPException(403, "请切换到原经营账号并核对绑定代次")
        return {"generationContract": None, "generationReport": None}
    if contract.get("platform") != row["platform"] or contract.get(
        "accountId", ""
    ) != row.get("accountId", ""):
        raise Conflict("稿件平台或经营账号与本版生成要求不一致")
    from web.manuscripts import Content

    current = api._content(
        Content(title=row["title"], body=row["body"], media=row["media"])
    )
    if current["mediaHashes"] != row.get("mediaHashes", []):
        raise Conflict("核对素材已变化，请重新选择并保存")
    row.setdefault("generationRevision", row["revision"])
    decision = row.get("generationReview")
    if review:
        if row["status"] != "draft":
            raise Conflict("已审核版本的依据不可替换，请先保存修订稿")
        decision = review.model_dump()
        if decision["digest"] != assess(item, row, api.web.OUTPUTS_DIR)["digest"]:
            raise Conflict("稿件或核对依据已变化，请重新检查")
    report = assess(item, row, api.web.OUTPUTS_DIR, review=decision)
    if review and (not report.get("review") or report["status"] == "blocked"):
        raise HTTPException(
            422,
            "请逐项填写明确结论和具体依据。仅参考目标可接受偏离，硬条件必须修正",
        )
    if enforce and report["status"] not in ("passed", "unconfigured"):
        raise Conflict("生成要求尚未满足，请修改稿件或完成本版人工核对后再审核交接")
    if review and decision != row.get("generationReview"):
        row["generationReview"] = decision
        row.setdefault("generationDecisions", []).append(
            {
                **decision,
                "revision": row["revision"],
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
    row["generationReport"] = report
    return {
        "generationContract": contract_summary(contract),
        "generationReport": report,
        "generationReviewHistory": review_history(row, report),
    }


def for_original(web, original, platform, account, *, snapshot=None, profile=None, fmt=None):
    return policy.prepare_original(web.OPERATING_ACCOUNTS, web.OUTPUTS_DIR, original, platform, account,
                                   snapshot=snapshot, profile=profile, fmt=fmt, project=ROOT, assess=assess)


def for_save(web, item, previous, req):
    from easel.manuscript_adaptations import generation_input

    if req.sourceGenerationId and req.adaptOperationId:
        raise Conflict("请只选择一个原改写结果")
    key = req.sourceGenerationId or req.adaptOperationId
    if key:
        snapshot = generation_input(web.OPERATING_ACCOUNTS, key, item, req)
        return intake_source(web.OPERATING_ACCOUNTS, item, req.platform, req.format, req.accountId, snapshot)
    same = previous and all(
        previous.get(k) == getattr(req, k)
        for k in ("platform", "accountId", "mode", "skill", "format")
    )
    target = (previous or {}).get("generationContract")
    if same and (_workflow_run(target) or not _intake(target) and not needs_intake_revision(item, previous)):
        return target
    source = intake_source(web.OPERATING_ACCOUNTS, item, req.platform, req.format, req.accountId,
                           target if same else None, target=target)
    if (
        source
        and item.get("generationOrigin") == "candidate"
        and source["platform"] == req.platform
        and source["accountId"] == req.accountId
        and req.mode != "skill"
    ):
        return source
    return freeze(
        web.OPERATING_ACCOUNTS,
        req.platform,
        req.accountId,
        skill=writing_skill(req),
        outputs=web.OUTPUTS_DIR,
        source=source,
    )
