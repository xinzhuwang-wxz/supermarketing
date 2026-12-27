"""Read a returned draft's verified inline image without replaying a workflow step."""

from fastapi import HTTPException

from . import editorial_flow_requirements as rules
from .editorial_flow_delivery import _media
from .editorial_flow_feeds import _active, verify_source
from .editorial_flow_revision import _owned
from .editorial_image_evidence import checked_image
from .skills_flow.graph import require
from .skills_flow.service import load


def _resolve(service, account, query):
    generation = service.account(account)
    with service.db() as db:
        run = load(db, account, "run", query["runId"])
    require(
        account
        and run["accountId"] == account
        and run["bindingGeneration"] == generation
        and run["flowId"] == query["flowId"]
        and run["version"] == query["version"]
        and run["source"] in ("ui", "schedule")
        and not run["trial"]
        and run["status"] == "waiting"
        and run.get("waitId") == query["waitId"],
        "请在原账号的待处理运行中核对退稿",
        403,
    )
    step = next((s for s in run["steps"] if s.get("waitId") == query["waitId"]), None)
    require(
        step
        and step["flowId"] == run["flowId"]
        and step["version"] == run["version"]
        and step["status"] == "waiting"
        and run["snapshot"]["nodes"][step["nodeId"]]["kind"] == "human"
        and step["inputs"].get("editorialRef") == query["editorialRef"],
        "退稿记录已变化，请刷新原运行",
        409,
    )
    ctx = dict(
        app=service.app,
        accountId=account,
        bindingGeneration=generation,
        flowId=run["flowId"],
        runId=run["id"],
        version=run["version"],
        source=run["source"],
        trial=False,
    )
    packet = _owned(ctx, step["inputs"], returned_preview=True)
    config = packet["config"]
    for key in packet.get("feedGrants", []):
        _active(ctx, key)
    if config.get("feed"):
        _active(ctx, config["feed"])
    rows = [
        row for row in packet.get("returned", []) if row.get("event") == query["event"]
    ]
    require(len(rows) == 1, "请核对原退稿", 409)
    story, history = rows[0]["story"], rows[0]["history"]
    revision = query["revision"]
    require(
        story["event"] == query["event"] and 1 <= revision <= len(history),
        "请核对退稿版次",
        409,
    )
    entry = history[revision - 1]
    draft, review = entry["draft"], entry["review"]
    report = review.get("generationReport") or {}
    require(
        report.get("digest") == query["digest"]
        and report.get("contractDigest") == rules.frozen(ctx, config)["digest"]
        and any(
            a["kind"] == "image"
            and a["role"] == "body"
            and a["digest"] == query["sha256"]
            for a in report.get("artifacts", [])
        ),
        "原检查记录未包含这张图",
        409,
    )
    images = [
        i for i in review.get("verifiedImages", []) if i["sha256"] == query["sha256"]
    ]
    require(len(images) == 1, "请核对本版已确认的正文配图", 409)
    for source in story["sources"]:
        verify_source(ctx, source)
    refs = [draft.get("titleRefs"), *draft.get("refs", [])]
    require(
        len(refs) == 1 + len(draft["paragraphs"])
        and all(
            group
            and all(
                type(i) is int
                and 0 <= i < len(story["sources"])
                and not story["sources"][i].get("withdrawn")
                for i in group
            )
            for group in refs
        )
        and review.get("sourceFooter")
        == rules.article(story, draft, config)[
            len("\n\n".join(draft["paragraphs"])) :
        ].strip(),
        "稿件引用已变化，请核对原始材料",
        409,
    )
    return ctx, story, draft, images[0]


def preview(service, account, query):
    ctx, story, draft, image = _resolve(service, account, query)
    writer=service.drafts()
    writer.check_outputs()
    media = _media(ctx, story, draft, inspect=True)

    def recheck():
        _resolve(service, account, query)
        writer.check_outputs()

    try:
        return checked_image(writer.outputs, draft, image, media, recheck)
    except (ValueError,OSError) as exc:
        raise HTTPException(409,"图位、原件或授权已变化，请核对原图") from exc
