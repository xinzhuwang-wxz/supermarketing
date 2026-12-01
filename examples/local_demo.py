"""Run a synthetic account workbench scenario against temporary SQLite ledgers."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest.mock import patch

from supermarketing.account_matrix import snapshot
from supermarketing.account_packages import AccountPackages, EMPTY
from supermarketing.manual_publish import build_package
from supermarketing.operating_accounts import AccountDirectory


def run_demo(root: Path) -> dict:
    with patch.dict("os.environ", {"SUPERMARKETING_OPERATIONS_DIR": str(root)}):
        directory = AccountDirectory(root)
    packages = AccountPackages(directory)
    platforms = {"bilibili"}

    learning_account = {
        "action": "create",
        "platform": "bilibili",
        "displayName": "Demo Learning Studio",
    }
    learning = directory.command("create-learning", learning_account, platforms)
    replay = directory.command("create-learning", learning_account, platforms)
    reviews = directory.command(
        "create-reviews",
        {
            "action": "create",
            "platform": "bilibili",
            "displayName": "Demo Review Studio",
        },
        platforms,
    )

    learning_id = learning["accountId"]
    reviews_id = reviews["accountId"]
    starting_package = packages.inspect(learning_id)
    audience = "First-time learners looking for step-by-step tutorials"
    candidate = packages.write(
        learning_id,
        "save-learning-candidate",
        {
            "action": "candidate",
            "revision": starting_package["revision"],
            "parent": starting_package["active"],
            "fields": {**EMPTY, "audience": audience},
        },
    )
    before_activation = packages.pin(learning_id)["version"]
    candidate_head = packages.inspect(learning_id)
    packages.write(
        learning_id,
        "activate-learning-candidate",
        {
            "action": "activate",
            "revision": candidate_head["revision"],
            "parent": starting_package["active"],
            "version": candidate["version"],
        },
    )

    learning_package = packages.pin(learning_id)
    reviews_package = packages.pin(reviews_id)
    matrix = snapshot(directory)
    if (
        matrix["total"] != 2
        or replay != learning
        or before_activation != starting_package["active"]
        or learning_package["version"] != candidate["version"]
        or learning_package["fields"]["audience"] != audience
        or reviews_package["fields"]["audience"]
        or any(account["bound"] for account in directory.list_accounts())
    ):
        raise RuntimeError("The synthetic account workbench scenario failed.")

    handoff = build_package(
        root / "outputs", "bilibili", "Starter lesson", "Three steps for a first project.",
        "tutorial", [], True, account_id=learning_id,
    )
    with ZipFile(handoff) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    if manifest["accountId"] != learning_id or manifest["status"] != "ready_for_manual_submission":
        raise RuntimeError("The handoff did not retain the reviewed account and state.")

    return {
        "handoffStatus": manifest["status"],
        "accountCount": matrix["total"],
        "createReplayReturnedSameAccount": replay == learning,
        "accounts": [
            {
                "name": account["displayName"],
                "platform": account["platform"],
                "activePackageVersion": package["version"],
                "audience": package["fields"]["audience"],
            }
            for account, package in (
                (learning, learning_package),
                (reviews, reviews_package),
            )
        ],
    }


if __name__ == "__main__":
    with TemporaryDirectory(prefix="supermarketing-demo-") as temporary:
        print(json.dumps(run_demo(Path(temporary).resolve()), indent=2))
