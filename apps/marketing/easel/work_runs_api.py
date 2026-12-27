"""Operator commands for durable account-owned execution runs."""

from typing import Literal
from uuid import UUID
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool
from .operating_accounts_api import selected_account
from .work_runs import WorkRuns
from .work_run_executor import WorkRunExecutor


class Start(BaseModel):
    continueFrom: UUID | None = None
    expectedComparison: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    reuseArtifacts: list[UUID] | None = Field(None, max_length=2)
    expectedEpoch: StrictInt | None = Field(None, ge=0)
    expectedRevision: StrictInt | None = Field(None, ge=1)
    reason: str | None = Field(None, max_length=2000)
    commandId: UUID
    compileId: str = Field(pattern=r"^[0-9a-f]{64}$")
    manifestId: UUID
    branch: str = Field(min_length=1, max_length=180)
    budgetCents: StrictInt | None = Field(default=None, ge=0, le=10**12)


class Command(BaseModel):
    routeChoice: str | None = Field(None, pattern="^[a-f0-9]{64}$", exclude_if=lambda v: v is None)
    commandId: UUID
    action: Literal[
        "enqueue",
        "dequeue",
        "claim",
        "renew",
        "retry",
        "handoff",
        "human",
        "revise",
        "cancel",
        "pause",
        "resume",
        "execute",
        "stop",
        "reconcile",
        "accept_late",
    ]
    node: str = Field(default="", max_length=49)
    actor: str = Field(default="", max_length=120)
    reason: str = Field(default="", max_length=2000)
    generation: StrictInt | None = Field(default=None, ge=1)
    ticketId: UUID | None = None
    expectedGeneration: StrictInt | None = Field(None, ge=0)
    queueGeneration: StrictInt | None = Field(None, ge=0)
    priority: StrictInt | None = Field(None, ge=0, le=2)
    notBefore: AwareDatetime | None = None
    quoteCents: StrictInt | None = Field(None, ge=0, le=10**12)
    leaseSeconds: int = Field(default=300, ge=1, le=3600)
    expectedRevision: StrictInt | None = Field(default=None, ge=1)
    evidence: str = Field(default="", max_length=3000)
    lateArtifact: UUID | None = None
    supplementManifestId: UUID | None = None
    questionId: UUID | None = None
    coverAssetId: UUID | None = None
    frame: Literal["fit", "near", "wide"] | None = None
    change: Literal["add", "replace", "budget", "supplement", "ask", "answer", "cover"] | None = None
    expectedEpoch: StrictInt | None = Field(None, ge=0)
    addNode: str = Field(default="", max_length=49)
    label: str = Field(default="", max_length=120)
    nodeKind: Literal["copy", "cover"] = "copy"
    dependsOn: list[str] = Field(default_factory=list, max_length=32)
    budgetCents: StrictInt | None = Field(default=None, ge=0, le=10**12)
    changes: str = Field(default="", max_length=4000)
    minutes: int = Field(default=0, ge=0, le=100000)
    content: str = Field(default="", max_length=1000000)
    contentBase64: str = Field(default="", max_length=32 * 1024 * 1024 * 4 // 3 + 4)
    mime: str = Field(default="", max_length=100)
    mode: Literal["dsh", "local", "simulation"] | None = None
    fault: Literal[
        "", "none", "unknown-after-send", "hold-after-spawn", "disconnect-after-model"
    ] = ""


class RequestFee(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    commandId: UUID
    requestId: UUID
    node: str = Field(min_length=1, max_length=49)
    generation: StrictInt = Field(ge=1)
    feeCents: StrictInt = Field(ge=0, le=10**12)
    billLine: str = Field(min_length=1, max_length=180)
    actor: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=1000)
    confirmed: StrictBool


def payload(data):
    # Keep signatures of persisted pre-upgrade commands stable.
    body = data.model_dump(mode="json")
    extra = ("continueFrom", "expectedEpoch", "expectedRevision", "reason", "reuseArtifacts", "expectedComparison") if isinstance(data, Start) else ("expectedGeneration", "ticketId", "queueGeneration", "priority", "expectedEpoch", "change", "lateArtifact", "supplementManifestId")
    if isinstance(data, Command):
        extra += ("questionId", "coverAssetId", "frame", "notBefore", "quoteCents")
    for field in extra:
        if body[field] is None:
            del body[field]
    return body


def routes(directory):
    router = APIRouter(prefix="/api/operating-accounts/{account}/works/{work}/runs")
    store = WorkRuns(directory)

    def scope(account, request):
        if selected_account(directory, request) != str(account):
            raise HTTPException(403, "请在对应经营账号操作该工作")
        return str(account)

    @router.get("")
    def runs(account: UUID, work: UUID, request: Request):
        return {
            "runs": store.list(scope(account, request), str(work)),
            "simulationEnabled": os.environ.get("SUPERMARKETING_RUN_FIXTURES") == "1",
        }

    @router.get("/{rid}/baseline-inputs")
    def baseline_inputs(account: UUID, work: UUID, rid: UUID, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return store.baseline_inputs(scope(account, request), str(work), str(rid))

    @router.get("/{rid}/baseline")
    def baseline(account: UUID, work: UUID, rid: UUID, request: Request, response: Response,
                 compileId: str, manifestId: UUID, branch: str):
        response.headers["Cache-Control"] = "private, no-store"
        return store.preview_baseline(scope(account, request), str(work), str(rid), compileId, str(manifestId), branch)

    @router.post("")
    def start(account: UUID, work: UUID, request: Request, data: Start):
        return store.create(
            scope(account, request), str(work), payload(data)
        )

    @router.get("/{rid}/artifacts/{node}")
    def artifact(account: UUID, work: UUID, rid: UUID, node: str, request: Request, candidate: UUID | None = None, historical: UUID | None = None, late: UUID | None = None):
        name, mime, raw = store.artifact(
            scope(account, request), str(work), str(rid), node, str(candidate) if candidate else None, str(historical) if historical else None, str(late) if late else None
        )
        return Response(
            raw,
            media_type=mime,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'attachment; filename="{name}"',
            },
        )

    @router.post("/{rid}/request-fees")
    def record_fee(account: UUID, work: UUID, rid: UUID, request: Request, data: RequestFee):
        if data.accountId != account:
            raise HTTPException(403, "账单不属于当前经营账号")
        if not data.confirmed:
            raise HTTPException(422, "请先核对原请求和账单明细")
        return store.record_fee(scope(account, request), str(work), str(rid), data.model_dump(mode="json"))

    @router.post("/{rid}/commands")
    async def command(
        account: UUID, work: UUID, rid: UUID, request: Request, data: Command
    ):
        owner = await run_in_threadpool(scope, account, request)
        view, context = await run_in_threadpool(
            store.prepare, owner, str(work), str(rid), payload(data)
        )
        if context is None:
            return view
        executor = WorkRunExecutor(directory.root)
        method = {
            "execute": executor.execute,
            "stop": executor.stop,
            "reconcile": executor.reconcile,
        }[context["action"]]
        try:
            receipt = await method(context)
        except (HTTPException, OSError, ValueError, TimeoutError) as exc:
            # Dispatch has been reserved. Missing or ambiguous transport receipts require original-request reconciliation.
            receipt = {
                **{
                    key: context[key]
                    for key in (
                        "accountId",
                        "workId",
                        "runId",
                        "node",
                        "generation",
                        "attemptId",
                        "requestId",
                        "manifestId",
                        "compileId",
                    )
                },
                "state": "unknown",
                "feeStatus": "unknown",
                "reason": str(
                    exc.detail
                    if isinstance(exc, HTTPException)
                    else "原执行器回执不可核实"
                ),
            }
        return await run_in_threadpool(store.settle, context, receipt)

    public = APIRouter()

    @public.get("/api/operating-accounts/run-health")
    def run_health(request: Request, response: Response):
        from .work_run_health import diagnostics

        response.headers["Cache-Control"] = "private, no-store"
        return diagnostics(directory, request)

    @public.get("/api/operating-accounts/{account}/compositions")
    def compositions(account: UUID, request: Request, response: Response, run: UUID | None = None, skill: str = ""):
        from .work_composition import inspect

        response.headers["Cache-Control"] = "private, no-store"
        return inspect(store, scope(account, request), run_id=str(run) if run else None, skill=skill)

    public.include_router(router)
    return public
