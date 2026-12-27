"""Compose native draft intake and immutable account rules independently of a browser host."""

from functools import partial
import os
from pathlib import Path

from . import manuscript_assessment as assessment
from .generation_capabilities import OPERATIONS
from .generation_contract import (
    _valid,
    freeze_contract,
    package_skills,
    resolve_installed_skill,
    render_contract,
)
from .manuscript_channels import DEFAULT_FORMAT
from .manuscript_drafts import DraftWriter, InvalidContent
from .manuscripts import Conflict
from .skill_preferences import preference_outputs, read_preferences

ROOT = Path(__file__).resolve().parents[1]


def _context(accounts, account, version, platform):
    if not account:
        return {"platform": platform}
    from .account_packages import AccountPackages

    return AccountPackages(accounts).generation_context(account, version)


def freeze(
    accounts,
    platform,
    account="",
    *,
    skill="",
    instruction="",
    preferences=None,
    outputs=None,
    source=None,
    draft_context=None,
    project=ROOT,
):
    # Editorial workflows are pinned at intake. An explicit rewrite may add requirements, never remove them.
    if source and source.get("workflow") and source.get("platform") == platform:
        if account != source.get("accountId"):
            raise Conflict("采编任务的原账号和平台已固定，请在所属账号核对")
        try:
            render_contract(source, include_skills=False)
        except ValueError:
            raise Conflict("原采编要求快照不可核验，请恢复原始记录") from None
    else:
        source = None
    version = source["packageVersion"] if source else None
    context = _context(accounts, account, version, platform)
    if source and context.get("binding_generation") != source.get("bindingGeneration"):
        raise Conflict("采编任务的账号绑定已变化，请核对原始任务")
    if context["platform"] != platform:
        raise Conflict("经营账号与生成平台不一致")
    if source and not skill and not instruction and not preferences:
        return source
    fields = context.get("package", {}).get("fields", {})
    skills = {s["name"]: s for s in source["skills"]} if source else {}
    root = project / "skills"
    requested = []
    primary = (source or {}).get("primarySkill", "")
    if skill:
        # Use the canonical installed ID (including skill-* aliases). Workflow
        # snapshots are authoritative even if the installed bundle later changes.
        if skill in skills:
            primary = skill
        elif "skill-" + skill in skills:
            primary = "skill-" + skill
        else:
            try:
                selected = resolve_installed_skill(skill, skills_root=root)
            except ValueError as exc:
                raise InvalidContent(str(exc)) from None
            primary = selected["name"]
            requested.append(selected)
        if primary in OPERATIONS:
            raise InvalidContent("此技能用于办理或查询业务，请为稿件选择写作技能")
    requested.extend(
        package_skills(
            context.get("package"),
            skills_root=root,
            selected=[*skills.values(), *requested],
        )
    )
    rules = dict((source or {}).get("preferences") or {})
    rules.update(preferences or {})
    for item in requested:
        key = item["name"]
        if key in skills:
            continue
        skills[key] = item
        try:
            prefs = read_preferences(
                project,
                key,
                outputs=preference_outputs(
                    accounts,
                    outputs or Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or project / "outputs"),
                    context.get("account_id", ""),
                    context.get("binding_generation"),
                ),
            )
        except (OSError, ValueError):
            raise Conflict("当前技能偏好无法读取，请先检查工作规则") from None
        if any(prefs.values()):
            rules[key] = prefs
    if fields.get("skills", "").strip():
        rules["accountSkills"] = fields["skills"]
    inherited = [
        {k: v for k, v in r.items() if k != "id"}
        for r in (source or {}).get("requirements", [])
        if not r["source"].startswith(("账号包 v", "技能 ")) and r["source"] not in ("运营偏好", "当次请求")
    ]
    return freeze_contract(
        **context,
        skills=list(skills.values()),
        primary_skill=primary,
        preferences=rules,
        request=instruction or (source or {}).get("request", ""),
        workflow=(source or {}).get("workflow") or draft_context,
        requirements=inherited,
    )


def intake_profile(item, platform, fmt):
    from easel import editorial_profiles

    try:
        return editorial_profiles.intake_profile(item.get("source", ""), platform, fmt)
    except (OSError, ValueError) as exc:
        raise Conflict(f"请核对来稿插件配置：{exc}") from None


def _intake(contract):
    workflow = (contract or {}).get("workflow") or {}
    if workflow.get("kind") == "ordinaryDraft" and workflow.get("origin") == "intakeProfile":
        return workflow
    return {}


def _workflow_run(contract):
    workflow = (contract or {}).get("workflow")
    return bool(workflow and workflow.get("kind") != "ordinaryDraft")


def _frozen_intake(contract):
    """Verify the private bytes in this edition without consulting today's installation."""
    from easel.editorial_flow_runtime import digest

    workflow = _intake(contract)
    if not workflow:
        return False
    try:
        if not _valid(contract):
            return False
        pinned = workflow["release"]["skills"]
        actual = {s["name"]: digest(s["files"]) for s in contract["skills"] if not s["missing"]}
        return bool(
            pinned and contract["requirements"] and all(actual.get(k) == v for k, v in pinned.items())
        )
    except (KeyError, AttributeError, ValueError, TypeError):
        return False


def intake_snapshot(accounts, profile, account, prior=None, *, restart=False):
    """Bind the selected plugin to a new edition, retaining the creator's pinned package."""
    from easel.editorial_flow_requirements import release
    from easel.editorial_profiles import load_skills

    platform = profile["platform"]
    if prior:
        if prior.get("accountId", "") != account or prior.get("platform") != platform:
            raise Conflict("原改写账号或平台与来稿不符")
        try:
            render_contract(prior, include_skills=False)
        except ValueError:
            raise Conflict("原改写要求快照不可核验，请恢复原始记录") from None
    prior = prior or {}
    context = _context(accounts, account, prior.get("packageVersion"), platform)
    if context["platform"] != platform or (
        prior and account and prior.get("bindingGeneration") != context["binding_generation"]
    ):
        raise Conflict("请核对原平台和账号绑定代次")
    try:
        installed = load_skills(profile)
    except (ValueError, OSError) as exc:
        raise Conflict(f"请恢复来稿插件的技能文件：{exc}") from None
    workflow = dict(
        kind="ordinaryDraft",
        origin="intakeProfile",
        method=profile["adapter"],
        profileId=profile["id"],
        source=profile["source"],
        format=profile["format"],
        release=release(profile["id"], selected=profile, skills=installed),
    )
    if restart:
        # A new writing task retains the package version but not the earlier primary task or prompt.
        prior = {}
    if prior.get("workflow") == workflow and _frozen_intake(prior):
        return prior
    previous = _intake(prior).get("release", {}).get("skills", {})
    skills = {
        s["name"]: s
        for s in prior.get("skills", [])
        if s["name"] not in previous or s["name"] == prior.get("primarySkill")
    }
    skills.update({s["name"]: s for s in installed})
    return freeze_contract(
        **context,
        skills=list(skills.values()),
        workflow=workflow,
        primary_skill=prior.get("primarySkill", ""),
        preferences=prior.get("preferences"),
        request=prior.get("request", ""),
    )


def intake_source(accounts, item, platform, fmt, account, prior=None, *, target=None):
    """Workflow resumes use their own immutable contract. Independent editions use the current plugin."""
    original = item.get("generationContract")
    if _workflow_run(prior or original):
        return prior or original
    profile = intake_profile(item, platform, fmt)
    if profile:
        if prior:
            return intake_snapshot(accounts, profile, account, prior)
        for anchor in (target, original):
            if (
                _intake(anchor)
                and anchor["platform"] == platform
                and anchor["accountId"] == account
                and _intake(anchor).get("format", "article") == fmt
            ):
                return intake_snapshot(accounts, profile, account, anchor, restart=True)
        return intake_snapshot(accounts, profile, account)
    for contract in (prior, target, original):
        workflow = _intake(contract)
        if workflow and contract["platform"] == platform and workflow.get("format", "article") == fmt:
            raise Conflict("请恢复原来稿插件后再修订本稿")
    return prior or (None if _intake(original) else original)


def needs_intake_revision(item, row):
    contract = row.get("generationContract")
    if _workflow_run(contract) or _frozen_intake(contract):
        return False
    if _intake(contract):
        return True
    original = item.get("generationContract") or {}
    workflow = _intake(original)
    if (
        workflow
        and original["platform"] == row["platform"]
        and workflow.get("format", "article") == row["format"]
    ):
        return True
    return bool(intake_profile(item, row["platform"], row["format"]))


def prepare_original(
    accounts,
    outputs,
    original,
    platform,
    account,
    *,
    snapshot=None,
    profile=None,
    fmt=None,
    project=ROOT,
    assess=assessment.assess,
):
    """Attach private inputs only at creation. Reading an old original never supplies new rules."""
    if fmt is None:
        fmt = DEFAULT_FORMAT[platform]
        if not _workflow_run(snapshot):
            profile = intake_profile(original, platform, fmt)
    if profile and not _workflow_run(snapshot):
        snapshot = intake_snapshot(accounts, profile, account, snapshot)
    contract = snapshot or freeze(accounts, platform, account, outputs=outputs, project=project)
    original["generationContract"] = contract
    if snapshot and (snapshot.get("workflow") or {}).get("kind") != "ordinaryDraft":
        original["generationOrigin"] = "candidate"
    view = dict(
        original,
        platform=platform,
        format=fmt,
    )
    original["generationReport"] = assess(original, view, outputs)


def writer(accounts, outputs, *, check_outputs=None, project=ROOT, assess=assessment.assess, reset=None):
    """Use the same store and snapshot policy in a cold worker, a scheduler, or an interactive host."""
    outputs = Path(outputs)
    if check_outputs is None:
        from .recovery import require_restored_outputs

        check_outputs = partial(require_restored_outputs, accounts.root, outputs)
    return DraftWriter(
        accounts=accounts,
        outputs=outputs,
        check_outputs=check_outputs,
        freeze=partial(freeze, accounts, outputs=outputs, project=project),
        prepare=partial(prepare_original, accounts, outputs, project=project, assess=assess),
        reset=reset,
        assess=assess,
    )
