"""One active version per grant. Private proof stays outside backed-up operations."""

from hmac import compare_digest
import json
import re
import secrets

from ..harnesses.store import write_json
from ..operating_accounts_api import sessions
from ..runtime_control import runtime_directory
from .graph import digest, require

DENIED = "委托已失效，请核对流程版本和授权账号"


def path(grant):
    require(isinstance(grant, str) and re.fullmatch("[0-9a-f]{32}", grant), DENIED, 403)
    folder = runtime_directory() / "skills-flow-grants"
    file = folder / (grant + ".json")
    require(not folder.is_symlink() and not file.is_symlink(), DENIED, 403)
    return file


def issue(service, key, generation, snapshot):
    grant = secrets.token_hex(16)
    file = path(grant)
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_json(
        file,
        {
            "accountId": key,
            "bindingGeneration": generation,
            "flowId": snapshot["flowId"],
            "digest": snapshot["digest"],
            "session": service.session,
            "workspace": digest(str(service.root.resolve())),
            "secret": secrets.token_hex(32),
        },
    )
    file.chmod(0o600)
    return grant


def read(grant):
    try:
        return json.loads(path(grant).read_text())
    except (ValueError, OSError):
        require(False, DENIED, 403)


def authorize(service, grant, proof):
    record = read(grant)
    require(
        proof.isascii()
        and compare_digest(record["secret"], proof)
        and record["workspace"] == digest(str(service.root.resolve())),
        DENIED,
        403,
    )
    return record


def verify(service, db, grant, record):
    from .service import load, version_of

    key = record["accountId"]
    flow = load(db, key, "flow", record["flowId"])
    require(
        flow.get("grantId") == grant
        and version_of(flow, flow["activeVersion"])["digest"] == record["digest"]
        and service.account(key) == record["bindingGeneration"],
        DENIED,
        403,
    )
    if key:
        with service.accounts.db() as directory:
            sessions(directory)
            require(
                directory.execute(
                    "SELECT 1 FROM account_session WHERE handle=? AND account_id=?", (record["session"], key)
                ).fetchone(),
                DENIED,
                403,
            )
    return flow
