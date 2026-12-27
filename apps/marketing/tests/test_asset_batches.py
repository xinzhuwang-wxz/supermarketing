"""Round-trip manifest receipts under binding changes, app restarts and lost replies."""

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import operating_accounts_api, sku_library
from easel.operating_accounts import AccountDirectory

BASE = "/api/sku-library"


def test_manifest_recovery_and_seal(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    monkeypatch.delenv("SUPERMARKETING_SHARED_OBJECT_DIR", raising=False)
    directory = AccountDirectory(tmp_path)
    accounts = [
        directory.command(
            str(uuid4()),
            {"action": "create", "displayName": label, "platform": "x"},
            {"x"},
        )["accountId"]
        for label in ("A", "B")
    ]
    owner, other = accounts

    def connect(account):
        app = FastAPI()
        app.include_router(operating_accounts_api.routes(directory, dict))
        app.include_router(sku_library.routes(directory))
        client = TestClient(app)
        assert client.post(f"/api/operating-accounts/{account}/select").is_success
        return client

    a, b = connect(owner), connect(other)
    product = dict(sku="test", variant="red")
    assert a.post(
        BASE + "/facts", json=dict(**product, fact="red", source="mock")
    ).is_success
    fields = dict(**product, visibility="accounts", use="production", source="camera")

    def prepare(batch, count, **settings):
        return dict(
            batch=batch,
            fields=fields,
            accountId=owner,
            bindingGeneration=0,
            settings=settings,
            files=[dict(id=str(uuid4()), name=f"sample-{i}.jpg") for i in range(count)],
        )

    def post(plan):
        return a.post(BASE + "/batches", json=plan)

    def upload(plan, index, data=b"one", **overrides):
        slot = plan["files"][index]
        return a.post(
            BASE + "/assets",
            files={"file": (slot["name"], data)},
            data={
                **fields,
                "commandId": slot["id"],
                "batch": plan["batch"],
                "ownerAccountId": owner,
                "bindingGeneration": 0,
                **overrides,
            },
        )

    def batch():
        return a.get(BASE).json()["batches"][0]

    first = prepare("spring", 3, target=2, topic="sensitive")
    assert post({**first, "bindingGeneration": 1}).status_code == 409
    assert post(first).is_success
    assert post(first).is_success
    assert batch()["manifest"]["total"] == 3
    assert not b.get(BASE).json()["batches"]
    assert upload(first, 0, use="research").status_code == 409
    assert upload(first, 0, commandId=str(uuid4())).status_code == 409
    original = upload(first, 0).json()
    assert upload(first, 1).json() == dict(**original, reused=True)
    assert upload(first, 2, b"").status_code == 422
    assert not batch()["sealed"]
    a = connect(owner)
    assert batch()["manifest"]["unique"] == 1
    assert len(batch()["manifest"]["pending"]) == 1
    assert upload(first, 2, b"two").is_success
    assert batch()["sealed"]
    assert batch()["manifest"]["evaluation"]["production"] == 2
    assert upload(first, 0).json() == original
    assert upload(first, 0, b"changed").status_code == 409
    assert post(prepare("spring", 1)).status_code == 409
    assert a.post(BASE + "/batches/spring/seal").json()["id"] == batch()["event"]
    assert len(a.get(BASE + "/events").json()) == 1
    assert not b.get(BASE).json()["batches"]
    assert b.post(BASE + "/batches/spring/seal").status_code == 409
    extra = prepare("summer", 2, supplement="spring")
    assert post(extra).is_success
    rev = batch()["manifest"]["revision"]
    assert upload(extra, 0).is_success
    path = BASE + "/batches/summer/seal"
    assert a.post(path, params=dict(revision=rev, partial=True)).status_code == 409
    rev = batch()["manifest"]["revision"]
    assert a.post(path, params=dict(revision=rev)).status_code == 409
    result = a.post(path, params=dict(revision=rev, partial=True)).json()
    assert result["id"] == batch()["event"]
    assert upload(extra, 1).status_code == 409
    assert batch()["manifest"]["evaluation"]["missing"] == 1
    assert batch()["manifest"]["settings"]["supplement"] == "spring"
    assert len(a.get(BASE + "/events").json()) == 2
    legacy = prepare("legacy", 1)
    old = upload(legacy, 0).json()
    append = prepare("legacy", 1)
    assert post(append).is_success
    assert upload(legacy, 0).json() == old
    assert upload(append, 0, b"other").is_success
    assert batch()["manifest"]["unique"] == 2
