"""Freeze private account inputs once per formal run, separate from exported flow objects."""

from contextlib import closing
import json
import sqlite3

from ..manuscripts import Conflict

from .graph import encode, require


def _commissions(snapshot):
    for pin in snapshot["nodes"].values():
        if "subflow" in pin:
            yield from _commissions(pin["subflow"])
        if "manuscript.create" in pin["permissions"] and pin["kind"] != "editorial.deliver":
            config = pin["config"] if pin["kind"] == "manuscript.draft" else {}
            yield config.get("primarySkill", "").strip(), config.get("instruction", "").strip()


def pin(writer, db, run):
    commissions = set(_commissions(run["snapshot"]))
    if run["trial"] or not commissions:
        return
    require(len(commissions) == 1, "同一轮待审稿共用一份要求，请统一主技能和委托或分开运行", 409)
    skill, instruction = commissions.pop()
    options = {k: v for k, v in (("skill", skill), ("instruction", instruction)) if v}
    account = run["accountId"]
    if not account:
        # An unassigned run can save to different platforms. There are no private
        # account inputs to capture and the draft destination is known at execution.
        require(not options, "请先选择经营账号，再按主技能或单次委托写入待审稿", 409)
        run["draftContractDigest"] = "unassigned"
        return
    intake = writer()
    platform = intake.accounts.get(account)["platform"]
    contract = intake.freeze(
        platform,
        account,
        **options,
        draft_context={
            "kind": "ordinaryDraft",
            "origin": "flow",
            "runId": run["id"],
            "flowId": run["flowId"],
            "version": run["version"],
            "flowDigest": run["snapshot"]["digest"],
        },
    )
    require(not contract["conflicts"], "；".join(contract["conflicts"]), 409)
    if skill:
        require(not contract["gaps"], "；".join(contract["gaps"]), 409)
    require(contract["bindingGeneration"] == run["bindingGeneration"], "固定写作要求时账号已变化", 409)
    db.execute("""CREATE TABLE IF NOT EXISTS draft_contract(
               run TEXT PRIMARY KEY, account TEXT NOT NULL, body TEXT NOT NULL)""")
    db.execute("INSERT INTO draft_contract VALUES(?,?,?)", (run["id"], account, encode(contract)))
    run["draftContractDigest"] = contract["digest"]


def read(ctx, platform, directory):
    from easel.generation_contract import render_contract

    require(not ctx["trial"], "试运行不能访问正式执行的写作要求", 403)
    account = ctx["accountId"]
    expected = ctx.get("draftContractDigest")
    if expected == "unassigned" and not account:
        return None
    require(account and expected, "原运行未固定写作要求，请保留原记录并新建运行", 409)
    source = directory.root / "skills-flow.sqlite3"
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT body FROM draft_contract WHERE run=? AND account=?", (ctx["runId"], account)
            ).fetchone()
        contract = json.loads(row[0]) if row else {}
        render_contract(contract, include_skills=False)
        owner = contract["workflow"]
        require(
            contract["digest"] == expected
            and contract["accountId"] == account
            and contract["bindingGeneration"] == ctx["bindingGeneration"]
            and contract["platform"] == platform
            and owner["runId"] == ctx["runId"]
            and owner["flowDigest"] == ctx["flowDigest"],
            "本次运行、账号或平台与原写作要求不一致，请核对原任务",
            409,
        )
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        raise Conflict("原运行的写作要求缺失或损坏，请恢复原快照") from None
    return contract


def create(writer, ctx, inputs, config):
    """Bind only trusted execution identity; graph inputs can supply prose and source evidence."""
    destination = config["platform"]
    trace = {k: ctx[k] for k in ("flowId", "runId", "accountId", "bindingGeneration", "actionId")}
    trace.update(platform=destination, flowVersion=ctx["version"])
    if ctx.get("policy"):
        trace["policy"] = ctx["policy"]
    return writer.create_flow_draft(
        destination=destination,
        content={k: inputs.get(k, "") for k in ("title", "body")},
        evidence={k: inputs[k] for k in ("sources", "evidence", "sourceUrl") if k in inputs},
        trace=trace,
        trial=ctx["trial"],
        guard=ctx["guard"],
        snapshot=lambda: read(ctx, destination, writer.accounts),
        expected_digest=ctx.get("draftContractDigest"),
    )
