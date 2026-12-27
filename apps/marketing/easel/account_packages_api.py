from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Request, Response, HTTPException
from pydantic import BaseModel, Field
from .account_packages import AccountPackages, EDITABLE_FIELDS, validate_requirements
from .package_releases import PackageReleases
from . import account_catalog, package_examples, style_references

ShortText = Annotated[str, Field(max_length=4000)]


class PackageCommand(BaseModel):
    commandId: UUID
    action: Literal["candidate", "activate", "share", "freeze", "apply", "rebase"]
    revision: int = Field(default=0, ge=0)
    parent: int = Field(default=0, ge=0)
    version: int = Field(default=0, ge=0)
    fields: dict[str, ShortText] = Field(default_factory=dict, max_length=len(EDITABLE_FIELDS))
    requirements: list[dict] | None = Field(default=None, max_length=64)
    styleReferences: list[style_references.StyleReference | package_examples.Example] | None = Field(default=None, max_length=34)
    targets: list[UUID] = Field(default_factory=list, max_length=1000)
    value: ShortText = ""
    field: str = Field(default="", max_length=40)
    batch: UUID | None = None
    target: UUID | None = None



class RequirementsPreview(BaseModel):
    requirements: list[dict] = Field(max_length=64)


class PackageTrial(BaseModel):
    version: int = Field(strict=True, ge=1, le=2**53 - 1)
    sample: str = Field(min_length=1, max_length=20000, pattern=r"\S")


class ReleaseCommand(BaseModel):
    commandId: UUID
    action: Literal["approve", "pause", "rollback"]
    revision: int = Field(ge=0)
    experimentId: UUID | None = None
    releaseId: UUID | None = None
    actor: Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
    evidence: ShortText = ""


def routes(store: AccountPackages, active):
    router = APIRouter()

    def scope(account_id, request):
        if active(request) != str(account_id):
            raise HTTPException(403, "私有账号包不属于当前经营账号")
        return str(account_id)

    router.include_router(account_catalog.routes(store, scope))

    @router.get("/{account_id}/package")
    def package(account_id: UUID, request: Request):
        return {**store.inspect(scope(account_id, request)), "goalEditable": True}

    @router.get("/{account_id}/package/batches")
    def batches(account_id: UUID, request: Request):
        return store.frozen_batches(scope(account_id, request))

    @router.post("/{account_id}/package")
    def write(account_id: UUID, body: PackageCommand, request: Request):
        account = scope(account_id, request)
        data = body.model_dump(mode="json", exclude={"commandId"})
        if data["requirements"] is None:
            data.pop("requirements")
        if data["styleReferences"] is None:
            data.pop("styleReferences")  # Preserve replay signatures from before media references.
        return store.write(account, str(body.commandId), data)

    @router.post("/{account_id}/package/trial")
    def trial(account_id: UUID, body: PackageTrial, request: Request):
        from .generation_contract import contract_summary, evaluate_contract, freeze_contract

        account = scope(account_id, request)
        context = store.generation_context(account, body.version)
        contract = freeze_contract(**context)
        report = evaluate_contract(contract, body=body.sample)
        scope(account_id, request)
        return {"generationContract": contract_summary(contract), "generationReport": report}

    @router.post("/{account_id}/package/requirements-preview")
    def requirements_preview(account_id: UUID, body: RequirementsPreview, request: Request):
        from .generation_contract import contract_summary, freeze_contract, package_readiness

        context = store.generation_context(scope(account_id, request))
        context["package"]["requirements"] = validate_requirements(body.requirements)
        summary = contract_summary(freeze_contract(**context))
        summary["readiness"] = package_readiness(context["package"]["requirements"], context["platform"])
        return summary

    @router.get("/{account_id}/package/example-source")
    def example_source(account_id: UUID, request: Request, assetId: UUID, assetVersion: int,
                       bindingGeneration: int, accessVersion: str | None = None, media: bool = False):
        from . import asset_knowledge, sku_library
        from .shared_objects import load_blob

        account = scope(account_id, request)
        current = store.directory.get(account)
        if current["bindingGeneration"] != bindingGeneration:
            raise HTTPException(409, "请重新选择当前账号下的案例")
        with sku_library.connect(store.directory.root) as db:
            asset = sku_library.allow(db, str(assetId), "production", account)
            access = asset_knowledge.access_version(db, asset)
            if asset["version"] != assetVersion or (accessVersion is not None and access != accessVersion):
                raise HTTPException(409, "素材版本或使用授权已变化，请重新选择")
            kind = package_examples.media_kind(asset)
            data = load_blob(db, "blob", asset["digest"])
            if media:
                if not accessVersion or kind == "text":
                    raise HTTPException(422, "请核对案例来源")
                return Response(data, media_type=asset["mime"], headers={
                    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                })
            return {"kind": kind, "accessVersion": access, "name": asset["name"],
                    **package_examples.describe(asset, data)}

    @router.get("/{account_id}/package/style-preview")
    def style_preview(account_id: UUID, request: Request, step: style_references.StyleStep,
                      assetId: UUID, assetVersion: int, start: float | None = None,
                      end: float | None = None):
        from pydantic import ValidationError

        account = scope(account_id, request)
        try:
            ref = style_references.StyleReference(step=step, assetId=assetId, assetVersion=assetVersion,
                                                  start=start, end=end)
        except ValidationError as exc:
            raise HTTPException(422, "风格参考的版本或片段时码无效") from exc
        mime, data = style_references.preview(store.directory.root, account, ref.model_dump(mode="json"))
        return Response(data, media_type=mime, headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    releases = PackageReleases(store.directory)

    @router.get("/{account_id}/package/releases")
    def release_history(account_id: UUID, request: Request):
        return releases.inspect(scope(account_id, request))

    @router.post("/{account_id}/package/releases")
    def release_command(account_id: UUID, body: ReleaseCommand, request: Request):
        return releases.write(scope(account_id, request), body.model_dump(mode="json"))

    return router
