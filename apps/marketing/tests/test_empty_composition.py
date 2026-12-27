def test_fresh_account_composition_is_empty_and_scoped(tmp_path, monkeypatch):
    from uuid import uuid4
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from easel import operating_accounts_api, work_runs_api
    from easel.operating_accounts import AccountDirectory

    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(directory, dict))
    app.include_router(work_runs_api.routes(directory))
    client = TestClient(app)
    owners = [
        directory.command(str(uuid4()), {"action": "create", "platform": "x", "displayName": "作品"}, {"x"})["accountId"]
        for _ in range(2)
    ]
    base = "/api/operating-accounts/"
    route = base + owners[0] + "/compositions"
    assert client.get(route).status_code == 403
    assert client.post(base + owners[0] + "/select").is_success
    response = client.get(route)
    assert response.is_success and response.json() == {"runs": []}
    assert "no-store" in response.headers["cache-control"]
    assert not (tmp_path / "signals.sqlite3").exists()
    assert client.get(route, params={"run": str(uuid4())}).status_code == 404
    assert client.post(base + owners[1] + "/select").is_success
    assert client.get(route).status_code == 403
