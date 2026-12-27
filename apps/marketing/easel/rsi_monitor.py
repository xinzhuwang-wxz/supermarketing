"""Admission and continued use of an independently reviewed local workflow method."""

from datetime import datetime
import json
import time

from fastapi import HTTPException

from .rsi_evaluation import DAYS, number
from .skills_flow.graph import digest, require

DIMENSIONS = {"value": "读者价值", "diversity": "多样性", "narrative": "叙事", "audience": "受众契合"}


def freeze_boundary(payload):
    """Pin adoption rules separately from the existing paired scoring contract."""
    payload["admission"] = dict(
        revision=1,
        dimensions=list(DIMENSIONS),
        standardDigest=digest(payload["standard"]),
        methodDigest=payload["objectVersion"]["digest"],
        sampleDigest=digest([u["inputDigest"] for u in payload["units"]]),
        evidenceDays=DAYS,
    )


def baseline_entries(data, since):
    """Ledger entries are newest first, including corrections with identical timestamps."""
    selected = {}
    rehearsals = {item["runId"] for item in data["feedback"] if item["classification"] == "synthetic"}
    for entry in data["feedback"]:
        if (
            not entry["revoked"]
            and entry["runId"] not in rehearsals
            and entry["classification"] == "operational"
            and entry["kind"] != "reader"
            and datetime.fromisoformat(entry["at"]).timestamp() >= since
        ):
            selected.setdefault(entry["runId"], entry)
    return selected


def evidence_issue(db, data, row, lookup):
    frozen = row["frozen"]
    boundary = frozen.get("admission")
    if not boundary:
        return ""  # Older approvals retain their frozen conditions.
    if (
        boundary["methodDigest"] != frozen["objectVersion"]["digest"]
        or boundary["standardDigest"] != digest(frozen["standard"])
        or boundary["sampleDigest"] != digest([u["inputDigest"] for u in frozen["units"]])
    ):
        return "候选、样本或评价标准与冻结摘要不一致，请重新冻结"
    since = time.time() - boundary["evidenceDays"] * 86400
    if datetime.fromisoformat(frozen["standard"]["window"][1]).timestamp() < since:
        return "原评价窗口已过期，请用近期样本重新冻结"
    current = {f["id"] for f in baseline_entries(data, since).values()}
    if set(frozen["feedbackIds"]) - current:
        return "原反馈已撤销、更新或过期，请核查反馈与基线并重新冻结"
    if frozen["classification"] != "measured":
        return ""
    for unit in frozen["units"]:
        if unit["createdAt"] < since:
            return "原运行超过实测窗口，请重新选取近期样本"
        try:
            live = lookup(db, data, unit["runId"])
        except HTTPException:
            return "原运行不再符合实测条件，请核查样本来源"
        if live["costPending"] or any(unit.get(k) != v for k, v in live.items()):
            return "原样本、来源或费用已变化，请核对原运行后重新冻结"
    return ""


def regressions(metrics, dimensions):
    failures = []
    for cohort, baseline in metrics["baseline"]["byCohort"].items():
        candidate = metrics["candidate"]["byCohort"].get(cohort)
        if not candidate:
            continue
        for key in dimensions:
            if (
                candidate.get(key) is not None
                and baseline.get(key) is not None
                and candidate[key] < baseline[key]
            ):
                failures.append(
                    dict(cohort=cohort, dimension=key, baseline=baseline[key], value=candidate[key])
                )
    return failures


def quality(row, entry, sample):
    """An optional live observation is always compared to the already frozen cohort."""
    require(
        isinstance(sample, dict) and set(sample) == {"cohort", *DIMENSIONS}, "请完整记录试用分组和四项质量"
    )
    cohort = sample["cohort"]
    baseline = row["review"]["metrics"]["baseline"]["byCohort"]
    require(isinstance(cohort, str) and cohort in baseline, "请选本次试验的原留出分组")
    for key in DIMENSIONS:
        number(sample[key], 100)
    entry["quality"] = sample
    entry["regressions"] = [
        dict(cohort=cohort, dimension=key, baseline=baseline[cohort][key], value=sample[key])
        for key in row["frozen"]["admission"]["dimensions"]
        if sample[key] < baseline[cohort][key]
    ]


def first_regression(failures):
    first = failures[0]
    return f"{first['cohort']} · {DIMENSIONS[first['dimension']]}低于基线，请核查同组作品"


def trial_usage(db, data, row):
    frozen = row["frozen"]
    settings = frozen["standard"]["settings"]
    expected = "synthetic" if frozen["classification"] == "synthetic" else "operational"
    latest, revoked = {}, set()
    for item in data["feedback"]:
        if item["policyId"] != row["id"] or item["kind"] == "reader" or item["classification"] != expected:
            continue
        if item["revoked"]:
            revoked.add(item["runId"])
        else:
            latest.setdefault(item["runId"], item)
    rows = []
    for (raw,) in db.execute(
        "SELECT body FROM objects WHERE account=? AND kind='run' AND instr(body,?)>0 ORDER BY rowid",
        (data["scope"]["accountId"], row["id"]),
    ):
        run = json.loads(raw)
        if run["trial"] or not any(p.get("id") == row["id"] for p in run.get("policies", {}).values()):
            continue
        entry = latest.get(run["id"])
        steps = [step.get("cost") for step in run["steps"]]
        execution = None if None in steps else sum(steps)
        # A manual cost describes the whole run, including the execution receipt.
        reported = entry["costFen"] if entry else None
        known = execution if not entry or reported is None or execution is None else max(execution, reported)
        failed = (
            run["status"] == "failed"
            or run.get("failedBeforeRecovery")
            or any(step["status"] == "failed" for step in run["steps"])
        )
        rows.append(
            dict(
                runId=run["id"],
                flowId=run["flowId"],
                status=run["status"],
                failed=bool(failed),
                executionFen=execution,
                reportedFen=reported,
                knownFen=known,
                feedbackId=entry["id"] if entry else None,
                kind=entry["kind"] if entry else None,
                revoked=run["id"] in revoked and not entry,
                quality=entry.get("quality") if entry else None,
                regressions=entry.get("regressions", []) if entry else [],
            )
        )
    evaluated = row["review"]["metrics"]["spentFen"]
    trial = sum(r["knownFen"] or 0 for r in rows)
    total = evaluated + trial if frozen.get("admission") else trial
    return dict(
        rows=rows,
        reviewFen=evaluated,
        trialFen=trial,
        totalFen=total,
        remainingFen=max(0, settings["budgetFen"] - total),
        remainingRuns=max(0, settings["trialRuns"] - len(rows)),
        covered=sum(bool(r["feedbackId"]) for r in rows),
        adopted=sum(r["kind"] == "adopt" for r in rows),
        unknownCosts=sum(
            r["knownFen"] is None or (r["feedbackId"] is not None and r["reportedFen"] is None) for r in rows
        ),
    )


def usage_issue(row, usage):
    cap = row["frozen"]["standard"]["settings"]["budgetFen"]
    for run in usage["rows"]:
        if run["failed"]:
            return "试用运行失败，已恢复基线，请核查在途记录"
        if run["kind"] in ("incident", "reject"):
            return "试用异常或退稿，原轮次保留供核查"
        if run["regressions"]:
            return first_regression(run["regressions"])
        if run["revoked"] and row["frozen"].get("admission"):
            return "试用反馈已撤销，缺少有效依据，请重新核对"
    if usage["unknownCosts"]:
        return "原轮费用未知，已恢复基线，请核对账单"
    if usage["totalFen"] > cap or (cap and row["frozen"].get("admission") and usage["totalFen"] == cap):
        return "试用预算已用尽，请核对盲评和试用费用"
    if not usage["remainingRuns"] or time.time() >= row["expiresAt"]:
        return "试用轮数或观察窗已结束，恢复基线"
    return ""
