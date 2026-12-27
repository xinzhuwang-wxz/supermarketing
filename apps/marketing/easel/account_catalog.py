"""Shared product manifests with immutable references to SKU facts and commercial observations."""

from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from . import sku_library

Text = Annotated[str, Field(min_length=1, max_length=300)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID


class Link(Command):
    sku: Text
    variant: Text
    version: int = Field(strict=True, ge=1, le=2**53 - 1)


class ShopSku(Command):
    variantId: UUID
    system: Text
    shop: Text
    externalSku: Text
    evidence: Text
    actor: Text
    factsDigest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Observation(Command):
    variantId: UUID
    kind: Literal["price", "stock"]
    channel: Text
    source: Text
    observedAt: AwareDatetime
    validUntil: AwareDatetime
    value: str = Field(default="", max_length=24)
    currency: Literal["CNY", "USD", "EUR", "HKD"] | None = None
    missingReason: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def validate_record(self):
        if self.validUntil <= self.observedAt:
            raise ValueError("有效期须晚于来源更新时间")
        if (self.kind == "price") != bool(self.currency):
            raise ValueError("仅价格观察需要币种")
        if bool(self.value) == bool(self.missingReason):
            raise ValueError("请填写观察值或缺失原因")
        if self.value:
            pattern = r"[0-9]{1,15}(?:\.[0-9]{1,2})?" if self.kind == "price" else r"[0-9]{1,15}"
            if not re.fullmatch(pattern, self.value):
                raise ValueError("价格最多两位小数，库存为非负整数")
        return self


class Confirm(Command):
    observationId: UUID
    actor: Text
    evidence: Text


class Release(Command):
    actor: Text
    factsDigest: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected: int = Field(ge=0, strict=True)
    observationIds: list[UUID] = Field(default_factory=list, max_length=200)


def utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def now():
    return utc(datetime.now(timezone.utc))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def schema(db):
    # AccountPackages owns the transaction and the stable product/variant IDs.
    for sql in (
        """CREATE TABLE IF NOT EXISTS catalog_shop_sku(
            variant TEXT NOT NULL REFERENCES package_variant(id), system TEXT NOT NULL,
            shop TEXT NOT NULL, sku TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(variant,system,shop,revision))""",
        """CREATE UNIQUE INDEX IF NOT EXISTS catalog_shop_current
            ON catalog_shop_sku(system,shop,sku) WHERE revision>0 AND json_extract(body,'$.current')=1""",
        """CREATE TABLE IF NOT EXISTS catalog_observation(
            id TEXT PRIMARY KEY, variant TEXT NOT NULL REFERENCES package_variant(id), body TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS catalog_observation_variant ON catalog_observation(variant)",
        """CREATE TABLE IF NOT EXISTS catalog_confirmation(
            observation TEXT PRIMARY KEY REFERENCES catalog_observation(id), body TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS catalog_version(
            product TEXT NOT NULL REFERENCES package_product(id), version INTEGER NOT NULL,
            body TEXT NOT NULL, PRIMARY KEY(product,version))""",
        """CREATE TABLE IF NOT EXISTS catalog_operation(
            id TEXT PRIMARY KEY, signature TEXT NOT NULL, receipt TEXT NOT NULL)""",
    ):
        db.execute(sql)


def check_reference(db, product, variant, fact, version):
    schema(db)
    if type(version) is not int or not 1 <= version <= 2**53 - 1:
        raise HTTPException(422, "目录版本无效")
    row = db.execute("SELECT body FROM catalog_version WHERE product=? AND version=?", (product, version)).fetchone()
    if not row or not any(item["variantId"] == variant and item["version"] == fact
                          for item in json.loads(row[0])["variants"]):
        raise HTTPException(409, "所选商品、变体和事实版本与目录快照不符")


def catalog(db, root, product):
    name = db.execute("SELECT name FROM package_product WHERE id=?", (product,)).fetchone()
    if not name:
        raise HTTPException(404, "商品主体不存在")
    at = now()
    variants = []
    with sku_library.connect(root) as library:
        for row in db.execute("SELECT * FROM package_variant WHERE product=? ORDER BY rowid", (product,)):
            fact = library.execute("""SELECT version,fact,source FROM facts WHERE sku=? AND variant=?
                ORDER BY version DESC LIMIT 1""", (row["sku"], row["variant"])).fetchone()
            variants.append(dict(variantId=row["id"], sku=row["sku"], variant=row["variant"],
                                 **(dict(fact) if fact else {"version": None})))
        history = []
        for row in db.execute("SELECT body FROM catalog_version WHERE product=? ORDER BY version DESC", (product,)):
            version = json.loads(row[0])
            for item in version["variants"]:
                fact = library.execute("SELECT fact,source FROM facts WHERE sku=? AND variant=? AND version=?",
                                       (item["sku"], item["variant"], item["version"])).fetchone()
                if fact and digest(dict(fact)) == item["factDigest"]:
                    item.update(dict(fact))
            history.append(version)
    records = []
    for row in db.execute("""SELECT o.body,c.body FROM catalog_observation o
        JOIN package_variant v ON v.id=o.variant LEFT JOIN catalog_confirmation c ON c.observation=o.id
        WHERE v.product=? ORDER BY json_extract(o.body,'$.observedAt') DESC,o.rowid DESC""", (product,)):
        record = json.loads(row[0])
        record["confirmation"] = json.loads(row[1]) if row[1] else None
        records.append(record)
    latest = set()
    for item in records:
        key = (item["variantId"], item["kind"], item["channel"].casefold())
        if key in latest:
            state = "superseded"
        elif not item["value"]:
            state = "missing"
        elif item["validUntil"] <= at:
            state = "expired"
        elif not item["confirmation"]:
            state = "pending"
        else:
            state = "confirmed"
        item["state"] = state
        latest.add(key)
    mappings = [json.loads(row[0]) for row in db.execute("""
        SELECT s.body FROM catalog_shop_sku s JOIN package_variant v ON v.id=s.variant
        WHERE v.product=? ORDER BY s.rowid DESC""", (product,))]
    return dict(productId=product, name=name[0], variants=variants, shopSkus=mappings,
                factsDigest=digest([variants, mappings] if mappings else variants),
                observations=records, history=history, checkedAt=at)


def change(db, root, product, req):
    if isinstance(req, Link):
        from .account_package_profile import pin_product

        key = req.model_dump(mode="json", exclude={"commandId"})
        return json.loads(pin_product(db, root, encode(dict(key, productId=product))))
    if isinstance(req, Observation):
        variant = str(req.variantId)
        if not db.execute("SELECT 1 FROM package_variant WHERE id=? AND product=?", (variant, product)).fetchone():
            raise HTTPException(409, "请核对商品和变体归属")
        at = now()
        if utc(req.observedAt) > at:
            raise HTTPException(422, "来源更新时间不能晚于取得时间")
        item = req.model_dump(mode="json", exclude={"commandId"})
        item.update(id=str(uuid4()), observedAt=utc(req.observedAt), validUntil=utc(req.validUntil), recordedAt=at)
        if req.value:
            item["value"] = format(Decimal(req.value), ".2f") if req.kind == "price" else str(int(req.value))
        db.execute("INSERT INTO catalog_observation VALUES(?,?,?)", (item["id"], variant, encode(item)))
        return item
    data = catalog(db, root, product)
    if isinstance(req, ShopSku):
        variant = str(req.variantId)
        if data["factsDigest"] != req.factsDigest or not any(v["variantId"] == variant for v in data["variants"]):
            raise HTTPException(409, "变体或店铺映射已变化，请刷新目录后核对")
        system, shop = req.system.casefold(), req.shop.casefold()
        previous = db.execute("""SELECT revision,sku FROM catalog_shop_sku
            WHERE variant=? AND system=? AND shop=? ORDER BY revision DESC LIMIT 1""",
                              (variant, system, shop)).fetchone()
        if db.execute("""SELECT 1 FROM catalog_shop_sku WHERE system=? AND shop=? AND sku=?
                      AND json_extract(body,'$.current')=1""", (system, shop, req.externalSku)).fetchone():
            raise HTTPException(409, "此来源和店铺的 SKU 已关联，请核对现有映射")
        revision = previous[0] + 1 if previous else 1
        if previous:
            db.execute("""UPDATE catalog_shop_sku SET body=json_set(body,'$.current',json('false'))
                WHERE variant=? AND system=? AND shop=? AND revision=?""", (variant, system, shop, previous[0]))
        item = req.model_dump(mode="json", exclude={"commandId", "factsDigest"})
        item.update(revision=revision, current=True, confirmedAt=now())
        db.execute("INSERT INTO catalog_shop_sku VALUES(?,?,?,?,?,?)",
                   (variant, system, shop, req.externalSku, revision, encode(item)))
        return item
    observations = {item["id"]: item for item in data["observations"]}
    if isinstance(req, Confirm):
        item = observations.get(str(req.observationId))
        if not item or item["state"] != "pending":
            raise HTTPException(409, "仅可确认当前有效且有值的待核观察，请刷新目录")
        result = dict(observationId=item["id"], actor=req.actor, evidence=req.evidence, confirmedAt=now())
        if item["validUntil"] <= result["confirmedAt"]:
            raise HTTPException(409, "观察已过期，请重新取得来源")
        db.execute("INSERT INTO catalog_confirmation VALUES(?,?)", (item["id"], encode(result)))
        return result
    if data["factsDigest"] != req.factsDigest or req.expected != len(data["history"]):
        raise HTTPException(409, "目录或商品事实已经变化，请刷新核对")
    if not data["variants"] or any(not v["version"] for v in data["variants"]):
        raise HTTPException(409, "商品存在缺失的事实，暂不能冻结")
    at = now()
    selected = list(dict.fromkeys(map(str, req.observationIds)))
    for key in selected:
        item = observations.get(key)
        if not item or item["state"] != "confirmed" or item["validUntil"] <= at:
            raise HTTPException(409, "所选观察已更新、已过期或未经确认，请重新核对")
    refs = [dict(variantId=v["variantId"], sku=v["sku"], variant=v["variant"], version=v["version"],
                 factDigest=digest({"fact": v["fact"], "source": v["source"]})) for v in data["variants"]]
    version = dict(productId=product, version=req.expected + 1, actor=req.actor, created=at,
                   variants=refs, observationIds=selected, shopSkus=[m for m in data["shopSkus"] if m["current"]])
    db.execute("INSERT INTO catalog_version VALUES(?,?,?)", (product, version["version"], encode(version)))
    return version


def routes(store, scope):
    router = APIRouter(prefix="/{account_id}/package/catalog/{product_id}")

    @router.get("")
    def read(account_id: UUID, product_id: UUID, request: Request):
        scope(account_id, request)
        with store.db() as db:
            schema(db)
            return catalog(db, store.directory.root, str(product_id))

    @router.get("/references")
    def referenced_versions(account_id: UUID, product_id: UUID, request: Request):
        from .creative_catalog import references

        account = scope(account_id, request)
        result = references(store.directory, account, str(product_id))
        scope(account_id, request)
        return {"accountId": account, "productId": str(product_id), "items": result}

    @router.post("")
    def record(account_id: UUID, product_id: UUID, request: Request, req: Link | ShopSku | Observation | Confirm | Release):
        account = scope(account_id, request)
        product = str(product_id)
        signature = digest([account, product, req.model_dump(mode="json")])
        command = str(req.commandId)
        with store.db() as db:
            schema(db)
            previous = db.execute("SELECT * FROM catalog_operation WHERE id=?", (command,)).fetchone()
            if previous:
                if previous["signature"] != signature:
                    raise HTTPException(409, "操作编号已用于其他商品或内容")
                return json.loads(previous["receipt"])
            value = change(db, store.directory.root, product, req)
            db.execute("INSERT INTO catalog_operation VALUES(?,?,?)", (command, signature, encode(value)))
            return value

    return router
