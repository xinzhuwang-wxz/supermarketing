"""Store mappings and candidate trials use the selected account and a fixed version."""

import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import operating_accounts_api, sku_library
from easel.account_packages import EMPTY
from easel.operating_accounts import AccountDirectory


def test_shop_sku_trial(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    owner = directory.command(str(uuid4()), dict(action="create", platform="x", displayName="门店"), {"x"})["accountId"]
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(directory, dict))
    app.include_router(sku_library.routes(directory))
    client = TestClient(app)
    base = f"/api/operating-accounts/{owner}"
    client.post(base + "/select").raise_for_status()
    package = base + "/package"
    for color in ("白", "蓝"):
        client.post("/api/sku-library/facts", json=dict(
            sku="test", variant=color, source="样衣", fact=color + "色长袖")).raise_for_status()
    product = json.dumps(dict(name="衬衣", sku="test", variant="白", version=1))
    client.post(package, json=dict(commandId=str(uuid4()), action="candidate",
                                   fields=dict(EMPTY, product=product), requirements=[
                                       dict(kind="length", min=10, max=20),
                                       dict(kind="review", value="核对上衣尺寸与颜色", rework="替换不符的参数后重新检查"),
                                   ])).raise_for_status()
    data = client.get(package).json()
    ref = json.loads(data["versions"][0]["fields"]["product"])
    endpoint = package + "/trial"
    sample = dict(version=1, sample="太短")
    assert TestClient(app).post(endpoint, json=sample).status_code == 403
    assert client.post(endpoint, json=sample).json()["generationReport"]["status"] == "blocked"
    assert client.post(endpoint, json=dict(sample, sample="白色长袖衬衣的袖口为白色")).json()["generationReport"]["status"] == "review"
    assert client.get(package).json() == data and data["active"] == 0
    url = package + "/catalog/" + ref["productId"]

    def read():
        return client.get(url).json()

    def post(**kwargs):
        payload = dict(commandId=str(uuid4()), **kwargs)
        result = client.post(url, json=payload).raise_for_status().json()
        assert client.post(url, json=payload).json() == result
        return result

    blue = post(sku="test", variant="蓝", version=1)
    initial = dict(system="S", shop="南店", externalSku="A", evidence="模拟订单", actor="核对席",
                   variantId=ref["variantId"], factsDigest=read()["factsDigest"])
    post(**initial)
    assert client.post(url, json=dict(initial, commandId=str(uuid4()), externalSku="B")).status_code == 409
    post(**dict(initial, shop="北店", factsDigest=read()["factsDigest"]))
    post(actor="主编", expected=0, factsDigest=read()["factsDigest"])
    conflict = dict(initial, commandId=str(uuid4()), variantId=blue["variantId"], factsDigest=read()["factsDigest"])
    assert client.post(url, json=conflict).status_code == 409
    updated = post(**dict(initial, externalSku="B", factsDigest=read()["factsDigest"]))
    assert updated["revision"] == 2
    result = read()
    assert [m["current"] for m in result["shopSkus"]] == [True, True, False]
    assert [m["externalSku"] for m in result["history"][0]["shopSkus"]] == ["A", "A"]
    assert TestClient(app).post(url, json=conflict).status_code == 403
