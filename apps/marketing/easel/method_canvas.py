"""Account-owned skill definitions, independent canvas layouts and offline trial builds."""
from hashlib import sha256
from io import BytesIO
import re
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from PIL import Image
from pydantic import BaseModel, Field

from . import sku_library, work_generation
from .account_packages import AccountPackages
from .shared_objects import load_blob
from .style_references import allowed_asset, cover_image

Text = Annotated[str, Field(min_length=1, max_length=500)]
NodeKey = Literal["source", "cover", "review"]
NODES = ("source", "cover", "review")
CHECKS = ("production-rights", "decodable-image", "pixel-budget", "square-cover")
DEFAULT = {
    "input": "素材原图", "output": "账号首图", "capability": "crop-cover", "example": "",
    "brief": "", "budget": 262144, "size": 384,
    "manualCriterion": "首图清楚展示账号所需的商品细节",
    "criteria": list(CHECKS), "edges": [["source", "cover"], ["cover", "review"]]
}
DEFAULT_LAYOUT = {k: {"x": i * 180, "y": 50} for i, k in enumerate(NODES)}


class Definition(BaseModel):
    input: Text
    output: Text
    capability: Text
    # Editorial guidance is optional. Hints belong to the UI, never to the manifest.
    example: str = Field(default="", max_length=500)
    brief: str = Field(default="", max_length=500)
    budget: int = Field(ge=1, le=16777216)
    size: int = Field(ge=32, le=2048)
    manualCriterion: str = Field(default="", max_length=500)
    criteria: list[Literal["production-rights", "decodable-image", "pixel-budget", "square-cover"]] = Field(min_length=1, max_length=4)
    edges: list[tuple[NodeKey, NodeKey]] = Field(max_length=9)


class Draft(BaseModel):
    parent: int = Field(ge=0)
    definition: Definition


class Point(BaseModel):
    x: float = Field(ge=-100000, le=100000)
    y: float = Field(ge=-100000, le=100000)


class Layout(BaseModel):
    revision: int = Field(ge=0)
    positions: dict[NodeKey, Point]


class Trial(BaseModel):
    version: int = Field(ge=0)
    assetId: UUID
    inputName: Text


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate_graph(rule, input_name):
    if input_name != rule["input"]:
        raise HTTPException(422, f"source：缺少具名输入 {rule['input']}")
    if rule["capability"] != "crop-cover":
        raise HTTPException(403, "cover：试编译只授权本地裁切首图")
    remaining = set(NODES)
    edges = {tuple(edge) for edge in rule["edges"]}
    while remaining:
        ready = {n for n in remaining if not any(src in remaining and dst == n for src, dst in edges)}
        if not ready:
            raise HTTPException(422, "连线含无终止循环：" + ", ".join(sorted(remaining)))
        remaining -= ready
    for edge in (("source", "cover"), ("cover", "review")):
        if edge not in edges:
            raise HTTPException(422, f"{edge[1]}：缺少来自 {edge[0]} 的输入")
    if rule["size"] ** 2 > rule["budget"]:
        raise HTTPException(422, "cover：输出像素超出预算")


def check_compilation_sources(directory, account, product):
    selection = product["selectionManifest"]
    package = AccountPackages(directory).pin(account, product["packageVersion"])
    cover_style = next((ref for ref in package["styleReferences"] if ref["step"] == "cover"), None)
    with sku_library.connect(directory.root) as db:
        source = sku_library.allow(db, selection["assetId"], "production", account=account)
        if source["version"] != selection["assetVersion"]:
            raise HTTPException(409, "素材版本已变化，请重新编译")
        if cover_style:
            allowed_asset(db, account, cover_style)


def read_compilation(directory, account, compile_id):
    """Read an immutable account-owned trial result, verifying source rights for later adoption."""
    with directory.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='method_compile'").fetchone():
            raise HTTPException(404, "找不到本账号的试编译")
        row = db.execute("SELECT body FROM method_compile WHERE account=? AND id=?", (str(account), compile_id)).fetchone()
        if row is None:
            raise HTTPException(404, "找不到本账号的试编译")
    result = json.loads(row["body"])
    check_compilation_sources(directory, str(account), result)
    return result


def compilation_catalog(directory, active):
    router = APIRouter()

    @router.get("/{account}/method-compilations")
    def list_compilations(account: UUID, request: Request):
        if active(request) != str(account):
            raise HTTPException(403, "请先切换至方法所属账号")
        with directory.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='method_compile'").fetchone():
                return []
            result = []
            for row in db.execute("SELECT body FROM method_compile WHERE account=? ORDER BY rowid DESC", (str(account),)):
                product = json.loads(row["body"])
                result.append({key: product[key] for key in
                               ("compileId","skill","definitionVersion","packageVersion","outputName","selectionManifest")})
            return result

    return router


def routes(directory, active):
    router = APIRouter(prefix="/{account}/methods/{skill}")

    def scope(account: UUID, skill: str, request: Request):
        if active(request) != str(account):
            raise HTTPException(403, "请先切换至方法所属账号")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,100}", skill):
            raise HTTPException(404, "技能不存在")
        return str(account), work_generation.resolve_method_skill(skill)["name"]

    def setup(db):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS method_rule(account TEXT,skill TEXT,version INTEGER,body TEXT NOT NULL,
              PRIMARY KEY(account,skill,version));
            CREATE TABLE IF NOT EXISTS method_layout(account TEXT,skill TEXT,revision INTEGER,body TEXT NOT NULL,
              PRIMARY KEY(account,skill));
            CREATE TABLE IF NOT EXISTS method_compile(id TEXT PRIMARY KEY,account TEXT,skill TEXT,body TEXT,png BLOB);
        """)
        db.execute("BEGIN IMMEDIATE")

    def versions(db, owner):
        rows = db.execute("SELECT version,body FROM method_rule WHERE account=? AND skill=? ORDER BY version", owner)
        return [{"version": 0, "definition": DEFAULT},
                *[{"version": r[0], "definition": json.loads(r[1])} for r in rows]]

    @router.get("")
    def state(account: UUID, skill: str, request: Request):
        owner = scope(account, skill, request)
        with directory.db() as db:
            setup(db)
            row = db.execute("SELECT revision,body FROM method_layout WHERE account=? AND skill=?", owner).fetchone()
            return {"activeVersion": 0, "versions": versions(db, owner), "layoutRevision": row[0] if row else 0,
                    "positions": json.loads(row[1]) if row else DEFAULT_LAYOUT}

    @router.post("/versions")
    def save(account: UUID, skill: str, request: Request, body: Draft):
        owner = scope(account, skill, request)
        with directory.db() as db:
            setup(db)
            head = versions(db, owner)[-1]
            rule = body.definition.model_dump(mode="json")
            if head["definition"] == rule:
                return {"version": head["version"]}
            if head["version"] != body.parent:
                raise HTTPException(409, "方法版本已变化，请重新载入")
            number = head["version"] + 1
            db.execute("INSERT INTO method_rule VALUES(?,?,?,?)", (*owner, number, encode(rule)))
            return {"version": number}

    @router.put("/layout")
    def layout(account: UUID, skill: str, request: Request, body: Layout):
        owner = scope(account, skill, request)
        if set(body.positions) != set(NODES):
            raise HTTPException(422, "布局必须覆盖全部节点")
        with directory.db() as db:
            setup(db)
            row = db.execute("SELECT revision FROM method_layout WHERE account=? AND skill=?", owner).fetchone()
            if (row[0] if row else 0) != body.revision:
                raise HTTPException(409, "布局已变更，请重新载入")
            revision = body.revision + 1
            db.execute("INSERT OR REPLACE INTO method_layout VALUES(?,?,?,?)",
                       (*owner, revision, encode(body.model_dump()["positions"])))
            return {"revision": revision}

    @router.post("/compilations")
    def compile_trial(account: UUID, skill: str, request: Request, body: Trial):
        owner = scope(account, skill, request)
        pack = AccountPackages(directory).pin(owner[0])
        cover_style = next((ref for ref in pack["styleReferences"] if ref["step"] == "cover"), None)
        with directory.db() as db:
            setup(db)
            options = versions(db, owner)
            if body.version >= len(options):
                raise HTTPException(404, "方法版本不存在")
            rule = options[body.version]["definition"]
            validate_graph(rule, body.inputName)
            with sku_library.connect(directory.root) as assets:
                asset = sku_library.allow(assets, str(body.assetId), "production", account=owner[0])
                if not asset["mime"].startswith("image/"):
                    raise HTTPException(422, "source：所选素材不是图像")
                raw = load_blob(assets, "blob", asset["digest"])
                reference_bytes = None
                if cover_style:
                    ref_asset = allowed_asset(assets, owner[0], cover_style)
                    reference_bytes = load_blob(assets, "blob", ref_asset["digest"])
                try:
                    with Image.open(BytesIO(raw)) as image:
                        source_format = image.format
                        source_size = list(image.size)
                        image.load()
                        cover = cover_image(image, rule["size"], reference_bytes)
                        buffer = BytesIO()
                        cover.save(buffer, "PNG")
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    raise HTTPException(422, "source：原件或风格参考像素无法完整解码") from error
                png = buffer.getvalue()
                with Image.open(BytesIO(png)) as rendered:
                    width, height = rendered.size
                    rendered.verify()
                observations = {
                    "production-rights": (asset["use"] == "production" and not asset["revoked"],
                                          f"{owner[0]} / {asset['id']} v{asset['version']}；制作及来源授权已核对"),
                    "decodable-image": (all(n > 0 for n in source_size), f"{source_format} {source_size[0]}×{source_size[1]} 已解码"),
                    "pixel-budget": (width * height <= rule["budget"], f"{width * height} / {rule['budget']} 像素"),
                    "square-cover": (width == height == rule["size"], f"输出 {width}×{height}；目标 {rule['size']}×{rule['size']}"),
                }
                coverage = [{"criterion": c, "passed": observations[c][0], "evidence": observations[c][1]}
                            for c in rule["criteria"]]
                if rule.get("manualCriterion"):
                    coverage.append({"criterion": rule["manualCriterion"], "passed": None, "evidence": "需要审稿人查看当前首图"})

                product = {"accountId":owner[0], "skill":owner[1], "definitionVersion":body.version,
                           "packageVersion":pack["version"], "inputName":rule["input"], "outputName":rule["output"],
                           "selectionManifest":{"assetId":str(body.assetId),"assetVersion":asset["version"],
                                                "sourceSha256":asset["digest"], "reason":rule["example"]},
                           "expressionBrief":{"audience":pack["fields"]["audience"], "rules":pack["fields"]["rules"],
                                              "direction":rule["brief"]},
                           "mediaRecipe":{"capability":rule["capability"], "width":width, "height":height,
                                          "pixelBudget":rule["budget"], "sha256":sha256(png).hexdigest()},
                           "acceptancePlan":coverage}
                key = sha256(encode(product).encode()).hexdigest()
                product["compileId"] = key
                db.execute("INSERT OR IGNORE INTO method_compile VALUES(?,?,?,?,?)", (key,*owner,encode(product),png))
                return product

    def read(account, skill, request, compile_id):
        owner = scope(account, skill, request)
        with directory.db() as db:
            setup(db)
            row = db.execute("SELECT body,png FROM method_compile WHERE account=? AND skill=? AND id=?", (*owner,compile_id)).fetchone()
            if not row:
                raise HTTPException(404, "找不到本账号的试编译")
            return json.loads(row["body"]), row["png"]

    @router.get("/compilations/{compile_id}")
    def compilation(account: UUID, skill: str, request: Request, compile_id: str):
        return read(account, skill, request, compile_id)[0]

    @router.get("/compilations/{compile_id}/preview.png")
    def preview(account: UUID, skill: str, request: Request, compile_id: str):
        product, png = read(account, skill, request, compile_id)
        check_compilation_sources(directory, str(account), product)
        return Response(png, media_type="image/png", headers={"Cache-Control":"no-store"})

    return router
