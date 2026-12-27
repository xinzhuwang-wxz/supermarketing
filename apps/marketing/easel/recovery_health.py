"""On-demand metadata diagnostics for the running instance, never a recovery command."""

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat

from fastapi import HTTPException

from . import calendar_stop_journal, recovery, recovery_fence as fence, shared_objects
from .runtime_control import RuntimeControlError
from .shared_sessions import WRITER_RECORD, configured_attachments, configured_sessions

UNAVAILABLE = (
    ValueError,
    TypeError,
    OSError,
    KeyError,
    AttributeError,
    RuntimeError,
    RuntimeControlError,
    sqlite3.Error,
    HTTPException,
    OverflowError,
)
MARKERS = (
    "hold.json",
    "release.json",
    "restore-origin.json",
    "writer-id",
    "journal-location",
    "reconciliation.json",
)


def _directory(path, *, writer=False):
    """Open the directory only. Do not read a session, secret or attachment."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if writer:
                try:
                    item = os.stat(WRITER_RECORD, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    return "shared"
                return "writer" if stat.S_ISREG(item.st_mode) else "unavailable"
            return "accessible"
        finally:
            os.close(fd)
    except (OSError, AttributeError, NotImplementedError):
        return "unavailable"


def _stores(runtime, operations, outputs):
    result = {"operations": _directory(operations), "outputs": _directory(outputs)}
    try:
        recovery.require_restored_outputs(operations, outputs)
    except UNAVAILABLE:
        result["outputs"] = "unverified"
    try:
        sessions = configured_sessions()
        result["sessions"] = _directory(sessions or runtime / "dsh" / "sessions", writer=bool(sessions))
    except UNAVAILABLE:
        sessions = None
        result["sessions"] = "unavailable"
    try:
        shared = configured_attachments(sessions)
        local = runtime / "dsh" / "attachments"
        result["attachments"] = (
            _directory(shared or local, writer=bool(shared))
            if shared or local.exists() or local.is_symlink()
            else "not_observed"
        )
    except UNAVAILABLE:
        result["attachments"] = "unavailable"
    try:
        mount = shared_objects.mounted()
        result["objects"] = _directory(mount.root) if mount else "not_configured"
    except UNAVAILABLE:
        result["objects"] = "unavailable"
    return result


def _stamp(control):
    """Unexpected links and non-regular control files must not be opened."""
    result = {}
    for key in MARKERS:
        try:
            info = (control / key).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("untrusted control")
        result[key] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return result


def _category(kind):
    if kind in ("work_model", "scheduled", "scheduled_cancel", "legacy"):
        return kind
    if kind.startswith("skill:"):
        return "skill"
    return "other"


def _late(db, cutoff, records, selection):
    """Only count unconfirmed intents attributable to the authenticated account."""
    counter = Counter()
    unrecorded = 0
    for row in db.execute("SELECT seq,kind,descriptor FROM intents WHERE seq>? ORDER BY seq", (cutoff,)):
        if str(row["seq"]) in records:
            continue
        unrecorded += 1
        descriptor = json.loads(row["descriptor"])
        if not isinstance(descriptor, dict):
            raise ValueError("invalid descriptor")
        if selection and descriptor.get("accountId") == selection[0]:
            counter[_category(row["kind"])] += 1
    return dict(categories=dict(counter), otherPending=unrecorded > sum(counter.values()))


def _phase(db, control, archive, cut, upper, markers, selection):
    writer = fence.read_writer_identity(control)
    owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
    if not owner or not fence.valid_writer_identity(owner["writer"]) or owner["sealed"] not in (0, 1):
        raise ValueError("journal owner")
    if "hold.json" in markers:
        hold = recovery.read_json(control / "hold.json")
        watermark = hold["watermark"]
        if type(watermark) is not int or watermark < 1 or watermark > cut["sequence"]:
            raise ValueError("hold watermark")
        if hold.get("sourceSealed") is True:
            if cut["writer"] != writer or watermark != cut["sequence"]:
                raise ValueError("sealed watermark")
            fence.archived_reconciliation(archive, cut, db)
            return dict(phase="source_sealed", watermark=watermark)
        if not fence.valid_writer_identity(hold["sourceWriter"]):
            raise ValueError("source owner")
        fence.prior_reconciliation(archive, control, db)
        if owner["writer"] not in (writer, hold["sourceWriter"]):
            return dict(phase="transferred", watermark=watermark)
        if "release.json" in markers:
            fence.validate_released_evidence(db, control, upper, require_release=True)
            return dict(phase="transfer_pending", watermark=watermark)
        if owner["writer"] != hold["sourceWriter"]:
            raise ValueError("missing release evidence")
        cutoff = hold["externalIntentSeq"]
        records = (
            recovery.read_json(control / "reconciliation.json") if "reconciliation.json" in markers else {}
        )
        fence.validate_reconciliation_entries(db, records)
        if (
            type(cutoff) is not int
            or not 0 <= cutoff <= upper
            or any(
                not seq.isdecimal() or str(int(seq)) != seq or not cutoff < int(seq) <= upper
                for seq in records
            )
        ):
            raise ValueError("reconciliation sequence")
        return dict(
            phase="target_frozen",
            watermark=watermark,
            baselineSeq=cutoff,
            sourceSealed=bool(owner["sealed"]),
            **_late(db, cutoff, records, selection),
        )
    if owner["writer"] != writer:
        return dict(phase="transferred")
    if owner["sealed"]:
        return dict(phase="source_sealed")
    fence.validate_released_evidence(
        db, control, upper, require_release=fence.needs_release_record(control, cut, writer)
    )
    fence.prior_reconciliation(archive, control, db)
    if "release.json" in markers:
        release = recovery.read_json(control / "release.json")
        return dict(phase="released", watermark=release["watermark"])
    return dict(phase="source")


def inspect_recovery(runtime, operations, outputs, selection=None):
    runtime, operations, outputs = map(Path, (runtime, operations, outputs))
    control = operations / fence.CONTROL
    state = dict(
        checkedAt=datetime.now(timezone.utc).isoformat(),
        phase="unverified",
        storage=_stores(runtime, operations, outputs),
        snapshot="unverified",
        archive="unverified",
        journal="unverified",
        selected=selection is not None,
    )
    issue = "control"
    try:
        fence.verify_restore_anchor(operations, runtime=runtime)
        markers = _stamp(control)
        if "hold.json" in markers:
            state["fence"] = "hold"
        elif "restore-origin.json" in markers and "release.json" not in markers:
            state["fence"] = "release_missing"
        issue = "journal"
        path = fence.journal_path(operations)
        if not path:
            if markers:
                raise ValueError("lost journal")
            state.update(phase="untracked", archive="not_configured", journal="not_configured")
        else:
            if not path.is_file():
                raise ValueError("lost journal")
            archive = path.parent
            issue = "archive"
            cut, tree = recovery.load_chain(archive)
            if not cut or not fence.valid_writer_identity(cut["writer"]):
                raise ValueError("no confirmed cut")
            created = datetime.fromisoformat(cut["createdAt"])
            if created.utcoffset() is None:
                raise ValueError("missing cut time zone")
            if not all(fence.valid_digest(value) for value in tree.values()):
                raise ValueError("invalid object index")
            state.update(
                archive="manifest",
                latestCut=cut["sequence"],
                cutAt=created.astimezone(timezone.utc).isoformat(),
                manifestFiles=len(tree),
                cutSeq=cut["externalIntentSeq"],
            )
            # Bound object metadata checks; only the offline CLI verifies bytes and databases.
            objects = dict.fromkeys(tree.values())
            sample = list(objects)[:1024]
            state["checkedObjects"] = len(sample)
            state["indexedObjects"] = len(objects)
            if sum(not fence.archive_entry(archive, f"objects/{sha}").is_file() for sha in sample):
                state["archive"] = "missing_objects"
            if (
                state["storage"]["outputs"] == "accessible"
                and cut.get("outputsRootIdentity") is not None
                and cut["writer"] == fence.read_writer_identity(control)
                and recovery.outputs_root_identity(outputs) != cut["outputsRootIdentity"]
            ):
                state["storage"]["outputs"] = "unverified"
            if (
                any(name.startswith("shared-objects/") for name in tree)
                and state["storage"]["objects"] == "not_configured"
            ):
                state["storage"]["objects"] = "unverified"
            if (
                any(name.startswith("dsh/attachments/") for name in tree)
                and state["storage"]["attachments"] == "not_observed"
            ):
                state["storage"]["attachments"] = "unverified"
            issue = "journal"
            with recovery._read_only_journal(path) as db:
                upper = fence.journal_watermark(db, cut["externalIntentSeq"], cut=cut)
                lower = cut.get("calendarSuppressionSeq")
                upper_calendar = calendar_stop_journal.watermark(db, lower or 0, required=lower is not None)
                state.update(
                    journal="bound" if cut.get("externalIntentSha256") else "legacy",
                    latestSeq=upper,
                    calendarSeq=upper_calendar,
                )
                issue = "ownership"
                outcome = _phase(db, control, archive, cut, upper, markers, selection)
            issue = "changed"
            if markers != _stamp(control) or path != fence.journal_path(operations):
                raise ValueError("control changed")
            state.update(outcome)
        if (
            any(value in ("unavailable", "unverified") for value in state["storage"].values())
            or state["archive"] == "missing_objects"
        ):
            state["snapshot"] = "blocked"
        elif state["phase"] in ("untracked", "source", "released"):
            state["snapshot"] = "stop_first"
        else:
            state["snapshot"] = "blocked"
    except UNAVAILABLE:
        state["issue"] = issue
    return state
