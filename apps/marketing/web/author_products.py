"""Select current SKU facts and explicitly licensed images for a local editorial draft."""

from __future__ import annotations

from io import BytesIO
from uuid import UUID, uuid4

from anyio import from_thread
from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from easel import sku_library
from easel.manual_publish import PLATFORMS
from easel.operating_accounts_api import selected_account
from easel.shared_objects import load_blob

_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sku: str = Field(min_length=1, max_length=100)
    variant: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=1)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    products: list[Product] = Field(min_length=1, max_length=100)
    images: list[UUID] = Field(default_factory=list, max_length=3)
    confirmed: StrictBool


def _asset(db, image_id):
    # Editorial files are workspace-readable. A restricted asset must never be
    # widened to workspace scope, even when the current account can view it.
    asset = sku_library.allow(db, image_id, "production", None)
    if asset["mime"] not in _EXTENSIONS:
        raise HTTPException(422, "请选择商品图片")
    if asset["fact_version"] != sku_library.latest(db, asset["sku"], asset["variant"]):
        raise HTTPException(409, "商品资料已更新，请核对图片适用的商品版本")
    return asset


def _products(db):
    facts = {
        (row["sku"], row["variant"]): {**dict(row), "images": []}
        for row in db.execute(
            """SELECT f.* FROM facts f JOIN
        (SELECT sku,variant,MAX(version) AS version FROM facts GROUP BY sku,variant)
        USING(sku,variant,version) ORDER BY f.sku,f.variant"""
        )
    }
    for row in db.execute(
        "SELECT id FROM asset WHERE revoked=0 AND use='production' AND mime LIKE 'image/%' ORDER BY rowid DESC"
    ):
        try:
            asset = _asset(db, row["id"])
        except HTTPException as exc:
            if exc.status_code in (403, 409):
                continue
            raise
        facts[(asset["sku"], asset["variant"])]["images"].append(
            {
                "id": asset["id"],
                "name": asset["name"],
                "source": asset["source"],
            }
        )
    return list(facts.values())


def routes(directory, import_media, require_outputs):
    """Read the workspace catalog, scope every action and reuse the media importer."""
    router = APIRouter(prefix="/api/author-products", tags=["author-products"])

    def active(account_id, request):
        account = str(account_id)
        if selected_account(directory, request) != account:
            raise HTTPException(403, "请先选中当前经营账号，再核对商品")
        if directory.get(account)["platform"] not in PLATFORMS:
            raise HTTPException(422, "当前平台不支持商品创作")
        require_outputs()

    @router.get("/{account_id}")
    def catalog(account_id: UUID, request: Request):
        active(account_id, request)
        with sku_library.connect(directory.root) as db:
            return {"products": _products(db)}

    @router.get("/{account_id}/images/{image_id}")
    def thumbnail(account_id: UUID, image_id: UUID, request: Request):
        active(account_id, request)
        with sku_library.connect(directory.root) as db:
            asset = _asset(db, str(image_id))
            data = load_blob(db, "blob", asset["digest"])
            return Response(
                data,
                media_type=asset["mime"],
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

    @router.post("/{account_id}/apply")
    def apply(account_id: UUID, request: Request, selection: Selection):
        active(account_id, request)
        if not selection.confirmed:
            raise HTTPException(422, "请先核对商品资料和图片")
        selected = {(row.sku, row.variant) for row in selection.products}
        if len(selected) != len(selection.products) or len(
            set(selection.images)
        ) != len(selection.images):
            raise HTTPException(422, "请勿重复选择商品或图片")
        with sku_library.connect(directory.root) as db:
            facts = []
            for row in selection.products:
                if sku_library.latest(db, row.sku, row.variant) != row.version:
                    raise HTTPException(409, "商品资料已变化，请刷新商品库后重选")
                fact = db.execute(
                    "SELECT fact FROM facts WHERE sku=? AND variant=? AND version=?",
                    (row.sku, row.variant, row.version),
                ).fetchone()
                facts.append(f"{row.sku}（{row.variant}） {fact['fact']}")
            product = "\n".join(facts)
            if len(product) > 4000:
                raise HTTPException(
                    422, "已选商品资料超过 4000 字，请减少选择或在商品库精简事实"
                )
            images = [_asset(db, str(i)) for i in selection.images]
            if any(
                (image["sku"], image["variant"]) not in selected for image in images
            ):
                raise HTTPException(409, "商品与图片不匹配，请重新选择")
            if len({asset["digest"] for asset in images}) != len(images):
                raise HTTPException(422, "所选商品图中有内容相同的图片，请只选一张")
            files = []
            for asset in images:
                data = load_blob(db, "blob", asset["digest"])
                name = f"商品-{asset['id']}.{_EXTENSIONS[asset['mime']]}"
                files.append(UploadFile(BytesIO(data), filename=name))
            # The SKU write transaction holds the same revision and rights until
            # the whole batch is adopted. Existing imports reuse their paths.
            if files:
                active(account_id, request)
                result = from_thread.run(import_media, files)
                saved = result["files"]
            else:
                saved = []
            tags = {}
            for asset, item in zip(images, saved, strict=True):
                tags[item["path"]] = f"{asset['sku']} {asset['variant']}"[:200]
                db.execute(
                    "INSERT INTO use_log(id,asset,version,purpose) VALUES(?,?,?,?)",
                    (str(uuid4()), asset["id"], asset["version"], "production"),
                )
            return {
                "product": product,
                "media": list(tags),
                "mediaTags": tags,
                "attached": False,
            }

    return router
