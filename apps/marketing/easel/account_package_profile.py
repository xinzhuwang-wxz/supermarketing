"""Optional account package metadata. A preference never confers platform access."""

import json
import re
from uuid import uuid4

from fastapi import HTTPException

from . import sku_library


PROFILE_FIELDS = {
    "brand": "品牌", "group": "分组", "positioning": "内容定位", "homepage": "账号主页",
    "product": "关联商品", "productUse": "商品适用范围",
    "visual": "视觉规则", "voice": "声音规则",
    "deliveryMode": "交付方式", "deliveryScope": "适用内容与审核条件",
    "handoff": "异常转人工条件", "feedbackMode": "反馈采集方式",
    "reconcile": "对账节奏与预算", "reminder": "提醒条件",
}
MODES = {
    "deliveryMode": {"人工交接", "平台草稿", "授权发表"},
    "feedbackMode": {"人工导入", "主动读取", "事件接收", "事件接收与主动对账"},
}


def check_field(key, value):
    if key in MODES and value and value not in MODES[key]:
        raise HTTPException(422, f"请选择有效的{PROFILE_FIELDS[key]}")
    if key in {"brand", "group", "positioning"} and (len(value) > 120 or "\n" in value):
        raise HTTPException(422, f"{PROFILE_FIELDS[key]}只支持单行，最多 120 个字符")


def public_profile(fields, version, selected):
    summary = {key: fields.get(key, "").strip() for key in ("brand", "group", "positioning", "deliveryMode")}
    summary["version"] = version
    if selected:
        rules = [
            line.strip()
            for key in ("rules", "visual", "voice", "preferences")
            for line in re.split(r"[\n；;。]", fields.get(key, ""))
            if line.strip()
        ]
        summary.update(skills=fields.get("skills", "")[:240], examples=fields.get("examples", "")[:160],
                       counterexamples=fields.get("counterexamples", "")[:160], goal=fields.get("goal", "")[:240], audience=fields.get("audience", "")[:240],
                       rules=[rule[:160] for rule in rules[:2]], feedbackMode=fields.get("feedbackMode", ""))
    return summary


def product_catalog(db):
    return [dict(row) for row in db.execute("""
        SELECT p.id AS productId,p.name,v.id AS variantId,v.sku,v.variant
        FROM package_product p JOIN package_variant v ON v.product=p.id ORDER BY p.name,v.variant
    """)]


def pin_product(db, root, value):
    """Resolve an explicitly selected library fact. Never infer a product from its SKU."""
    try:
        ref = json.loads(value)
        sku, variant, version = ref["sku"], ref["variant"], ref["version"]
        name = ref.get("name", "").strip()
        product = ref.get("productId", "")
        variant_id = ref.get("variantId", "")
        if (not all(isinstance(item, str) for item in (sku, variant, product, variant_id))
                or type(version) is not int or not 1 <= version <= 2**53 - 1 or len(name) > 120):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        raise HTTPException(422, "请选择商品、变体及事实版本") from exc
    with sku_library.connect(root) as library:
        fact = library.execute(
            "SELECT 1 FROM facts WHERE sku=? AND variant=? AND version=?", (sku, variant, version)
        ).fetchone()
        if not fact:
            raise HTTPException(409, "关联商品事实版本不存在，请刷新商品目录")
    mapped = db.execute("""
        SELECT p.id,p.name,v.id FROM package_variant v JOIN package_product p ON p.id=v.product
        WHERE v.sku=? AND v.variant=?
    """, (sku, variant)).fetchone()
    if mapped:
        if (product and mapped[0] != product) or (variant_id and mapped[2] != variant_id) or (not product and mapped[1] != name):
            raise HTTPException(409, "商品归属已变化，请刷新后核对原变体")
        product, name, variant_id = mapped
    else:
        if variant_id:
            raise HTTPException(409, "请核对商品变体归属")
        if product:
            row = db.execute("SELECT name FROM package_product WHERE id=?", (product,)).fetchone()
            if not row:
                raise HTTPException(409, "商品主体不存在")
            name = row[0]
        elif name:
            product = str(uuid4())
            db.execute("INSERT INTO package_product VALUES (?,?)", (product, name))
        else:
            raise HTTPException(422, "请指定商品主体")
        variant_id = str(uuid4())
        db.execute("INSERT INTO package_variant VALUES (?,?,?,?)", (variant_id, product, sku, variant))
    result = dict(productId=product, variantId=variant_id, name=name, sku=sku, variant=variant, version=version)
    if "catalogVersion" in ref:
        from .account_catalog import check_reference

        check_reference(db, product, variant_id, version, ref["catalogVersion"])
        result["catalogVersion"] = ref["catalogVersion"]
    return json.dumps(result, ensure_ascii=False)
