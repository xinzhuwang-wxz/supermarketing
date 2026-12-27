"""Run the library workshop in a disposable process. See examples/README.md."""

import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

APP = Path(__file__).resolve().parents[1] / "apps" / "marketing"
CHANNEL = "wechat-oa"
ACCOUNTS = "/api/operating-accounts"
BRIEF = {
    "title": "河湾公共图书馆｜声音地图工作坊",
    "note": "周六下午两点至三点，二楼故事室。面向六至十岁儿童及陪同家长，"
    "共十二组家庭。免费，当天一点半起在一楼服务台领号，每组一张。馆内提供纸笔。",
    "source": "虚构活动简报",
    "status": "pending",
}
EDITIONS = {
    "library": (
        "河湾馆讯",
        "周六来画声音地图，先到一楼领号",
        "先在一楼领号，再去二楼故事室。纸和笔都备好了，空手来就行。",
    ),
    "family": (
        "亲子共读",
        "闭上眼睛，你能画出图书馆吗？",
        "翻书声离你有多远？和孩子各画一张听到的地图，看看你们把同一种声音画在了哪里。",
    ),
}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen", "os.system"}:
        raise RuntimeError(f"Offline example blocked {event}")


def open_desk(outputs):
    """Mount the account and editorial routes in memory, without the server or its workers."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from easel import operating_accounts_api
    from easel.operating_accounts import AccountDirectory
    from easel.recovery import require_restored_outputs
    from skills.shared.scripts import calendar_ops
    from web import editorial_desk
    from web.idea_routes import IdeaAPI

    accounts = AccountDirectory(APP)
    host = SimpleNamespace(
        OUTPUTS_DIR=outputs,
        OPERATING_ACCOUNTS=accounts,
        IDEAS_FILE=outputs / "_ideas.json",
        _require_restored_outputs=lambda: require_restored_outputs(accounts.root, outputs),
        _calendar_ops=lambda: calendar_ops,
    )
    ideas = IdeaAPI(host)
    host._read_ideas = ideas.read
    host._ideas_file_lock = ideas.lock
    host._public_idea = ideas.public
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(accounts, lambda: {CHANNEL: {"name": "公众号"}}))
    app.include_router(editorial_desk.routes(host))
    return TestClient(app), ideas


def post(client, path, data=None):
    return client.post(path, json=data).raise_for_status().json()


def select(client, account):
    post(client, f"{ACCOUNTS}/{account['accountId']}/select")


def create_drafts(outputs):
    client, ideas = open_desk(outputs)
    drafts = []
    with client:
        # A single shared, unowned idea. The account is selected at draft creation.
        with ideas.ledger() as ledger:
            idea = ledger.create(BRIEF, str(uuid4()), None, validate_shared)
        path = f"/api/ideas/{idea['id']}/manuscripts"
        for key, (name, title, intro) in EDITIONS.items():
            account = post(
                client,
                ACCOUNTS + "/commands",
                dict(commandId=str(uuid4()), action="create", platform=CHANNEL, displayName=name),
            )
            check(not account["bound"], "Unexpected account binding")
            select(client, account)
            create = dict(
                requestId="draft-" + key,
                ideaRevision=idea["revision"],
                platform=CHANNEL,
                accountId=account["accountId"],
                bindingGeneration=account["bindingGeneration"],
            )
            receipt = post(client, path, create)
            edits = f"/api/manuscripts/{receipt['manuscriptId']}/variants/{receipt['variantId']}/edits"
            change = dict(
                action="edit",
                requestId="edit-" + key,
                baseRevision=1,
                title=title,
                body=intro + "\n\n" + idea["note"],
            )
            result = post(client, edits, change)
            check(result["status"] == "applied" and result["revision"] == 2, "Edit failed")
            drafts.append(
                SimpleNamespace(
                    key=key,
                    account=account,
                    create=create,
                    receipt=receipt,
                    edits=edits,
                    change=change,
                    result=result,
                )
            )
        first = drafts[0]
        check(client.get(first.edits).status_code == 403, "Cross-account read allowed")
        foreign_edit = dict(first.change, requestId="wrong-account", baseRevision=2, title="另一场活动")
        check(client.post(first.edits, json=foreign_edit).status_code == 403, "Cross-account edit allowed")
    return path, drafts


def validate_shared(row, is_new):
    check(not row.get("accountId"), "Expected a shared library brief")


def recover(outputs, path, drafts, destination):
    from easel.manual_publish import build_package, publishing_mode

    mode = publishing_mode(os.environ)
    check(mode == "manual", "Unexpected publishing mode")
    summary = dict(mode=mode, review="simulated", source=BRIEF, drafts=[])
    client, _ = open_desk(outputs)
    with client:
        check(client.get(drafts[0].edits).status_code == 403, "Missing account accepted")
        for draft in drafts:
            select(client, draft.account)
            history = client.get(draft.edits).raise_for_status().json()
            check(history["snapshots"]["1"]["body"] == BRIEF["note"], "Missing original brief")
            operation = history["operations"][draft.change["requestId"]]
            check(operation["result"] == draft.result, "Original receipt missing")
            check(post(client, path, draft.create) == draft.receipt, "Duplicate creation")
            check(post(client, draft.edits, draft.change) == draft.result, "Duplicate edit")
            changed = dict(draft.change, title="另一场活动")
            check(client.post(draft.edits, json=changed).status_code == 409, "Request ID reused")
            check(client.get(path).raise_for_status().json() == [draft.receipt], "Unexpected draft list")
            after = client.get(draft.edits).raise_for_status().json()
            check(after == history and history["revision"] == 2, "Unexpected additional revision")

            row = history["snapshots"]["2"]
            check(
                row["accountId"] == draft.account["accountId"]
                and row["body"] == draft.change["body"]
                and row["title"] == draft.change["title"],
                "Draft mismatch",
            )
            # Exercise only the packager's review flag for the fictional copy.
            # No review decision, schedule or publication receipt is written.
            package = build_package(
                outputs,
                row["platform"],
                row["title"],
                row["body"],
                row["tags"],
                row["media"],
                reviewed=True,
                account_id=row["accountId"],
                account_name=draft.account["displayName"],
                binding_generation=row["editorialGeneration"],
                track_publication=False,
                operation_id=draft.change["requestId"],
            )
            with ZipFile(package) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                check(
                    manifest["accountId"] == row["accountId"] and archive.testzip() is None, "Invalid package"
                )
            filename = draft.key + ".zip"
            if destination:
                with (destination / filename).open("xb") as stream:
                    stream.write(package.read_bytes())
            summary["drafts"].append(
                dict(
                    draft.receipt,
                    name=draft.account["displayName"],
                    title=row["title"],
                    revision=row["revision"],
                    edit=operation["result"],
                    package=filename,
                    status=manifest["status"],
                )
            )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Keep the two example ZIPs in a new directory")
    target = parser.parse_args().output
    if target:
        target = target.absolute()
        try:
            target.mkdir(mode=0o700)
        except OSError as error:
            parser.error(str(error))

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(APP))
    sys.addaudithook(offline)
    with TemporaryDirectory(prefix="library-") as folder:
        root = Path(folder).resolve()
        previous = Path.cwd()
        os.environ.clear()
        os.environ.update(
            HOME=str(root),
            USERPROFILE=str(root),
            EASEL_ROOT=str(root),
            SUPERMARKETING_OUTPUTS_DIR=str(root / "outputs"),
            SUPERMARKETING_OPERATIONS_DIR=str(root / "operations"),
            SUPERMARKETING_RUNTIME_DIR=str(root / "runtime"),
        )
        os.chdir(root)
        try:
            outputs = root / "outputs"
            outputs.mkdir()
            path, drafts = create_drafts(outputs)
            summary = recover(outputs, path, drafts, target)
        finally:
            os.chdir(previous)
    text = json.dumps(summary, indent=2, ensure_ascii=False)
    if target:
        with (target / "summary.json").open("x", encoding="utf-8") as stream:
            print(text, file=stream)
    print(text)


if __name__ == "__main__":
    main()
