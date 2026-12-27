"""A human canvas action, never serialized into a graph or delegated to a runner."""

from copy import deepcopy
import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field

from easel import editorial_commands as cmd, manuscript_edits as edits
from easel.manuscripts import Conflict, Missing, _fingerprint
from web.business_access import checked_scope
from web.editorial_desk import Desk, _apply, _variant


class Target(cmd.Command):
    manuscriptId: str = Field(pattern=r"^[a-f0-9]{32}$")
    variantId: str = Field(pattern=r"^[a-f0-9]{32}$")
    selection: str = Field(pattern=r"^[a-f0-9]{64}$")


class Proposal(Target):
    change: cmd.Source | cmd.Copy
    preview: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")


def routes(web):
    router = APIRouter(prefix="/handoff")
    desk = Desk(web)

    def check(request, response, account, generation):
        response.headers["Cache-Control"] = "private, no-store"
        if "X-Flow-Grant" in request.headers or "X-Editorial-Grant" in request.headers:
            raise HTTPException(403, "请从本机画布接手稿件")
        checked_scope(web, request, account, generation)

    def active(request, item, variant, account, generation, target=None):
        scope = desk._scope(item, variant, request)
        record = cmd.read_grants().get(desk._lookup(item["id"], variant["id"]), {})
        if (
            not record.get("grantId")
            or record.get("scope") != scope
            or (scope["accountId"], scope["generation"]) != (account, generation)
        ):
            raise HTTPException(403, cmd.DENIED)
        # An opaque selection is not a credential. Every access checks the live browser
        # session, current subject and grant under the same lock as revocation.
        selection = _fingerprint(["canvas", scope, record["grantId"]])
        if target and not hmac.compare_digest(selection, target.selection):
            raise HTTPException(403, "原授权已变化，请重新选择稿件")
        return record, selection

    @router.get("")
    def choices(
        request: Request,
        response: Response,
        accountId: str,
        generation: int | None = None,
    ):
        check(request, response, accountId, generation)
        rows = []
        with desk._store() as store:
            for lookup, record in cmd.read_grants().items():
                scope = record.get("scope", {})
                if not record.get("grantId") or scope.get("accountId") != accountId:
                    continue
                key, vid = scope["manuscriptId"], scope["variantId"]
                if desk._lookup(key, vid) != lookup:
                    continue
                try:
                    with store.edit(key) as item:
                        variant = _variant(item, vid)
                        _, selection = active(
                            request, item, variant, accountId, generation
                        )
                        rows.append(
                            dict(
                                manuscriptId=key,
                                variantId=vid,
                                selection=selection,
                                title=variant["title"],
                                revision=variant["revision"],
                                platform=variant["platform"],
                            )
                        )
                except (HTTPException, Conflict, Missing):
                    continue
        check(request, response, accountId, generation)
        return rows

    @router.post("/read")
    def read(
        target: Target,
        request: Request,
        response: Response,
        accountId: str,
        generation: int | None = None,
    ):
        check(request, response, accountId, generation)
        with desk._store() as store, store.edit(target.manuscriptId) as item:
            variant = _variant(item, target.variantId)
            _, selection = active(request, item, variant, accountId, generation, target)
            history = edits.get_edit_history(item, target.variantId)
            receipts = [
                op["result"]
                for op in history["operations"].values()
                if op["actor"] == "Agent/canvas/" + selection
            ]
            return dict(
                title=variant["title"],
                body=variant["body"],
                revision=variant["revision"],
                originalTitle=item["title"],
                originalBody=item["body"],
                receipts=sorted(receipts, key=lambda r: r["revision"], reverse=True),
            )

    @router.post("/change")
    def change(
        req: Proposal,
        request: Request,
        response: Response,
        accountId: str,
        generation: int | None = None,
    ):
        check(request, response, accountId, generation)
        with (
            desk._store() as store,
            store.media_lock(),
            store.edit(req.manuscriptId) as item,
        ):
            variant = _variant(item, req.variantId)
            record, selection = active(
                request, item, variant, accountId, generation, req
            )
            actor = "canvas/" + selection
            command = req.change
            history = edits.get_edit_history(item, req.variantId)
            base = history["snapshots"].get(str(command.baseRevision))
            if not base:
                raise Conflict("原版本不可用，请重新读取稿件")
            digest = _fingerprint([selection, command.model_dump(), base])
            proof = hmac.digest(
                record["token"].encode(), digest.encode(), "sha256"
            ).hex()
            if not req.preview:
                if command.baseRevision != variant["revision"]:
                    raise Conflict("原稿已有新版，请重新读取后试运行")
                desk._require_open(item, variant)
                sample = deepcopy(item)
                candidate = _variant(sample, req.variantId)
                result = _apply(sample, candidate, command, agent=actor)
                return dict(
                    preview=proof,
                    conflict=result["status"] == "conflict",
                    title=candidate["title"],
                    body=candidate["body"],
                )
            if not hmac.compare_digest(req.preview, proof):
                raise Conflict("试运行内容或授权已变化，请重新试运行")
            check(request, response, accountId, generation)
            return dict(receipt=desk._change(item, variant, command, agent=actor))

    return router
