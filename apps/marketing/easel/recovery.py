"""Offline common-watermark archives and external-intent reconciliation."""

import argparse
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time
from uuid import uuid4

from fastapi import HTTPException

from . import calendar_stop_journal, shared_objects
from .legacy_import import indexed_files
from .recovery_access import detach_access
from .recovery_fence import (
    CONTROL,
    RESTORE_ANCHOR,
    RestoredControlsUnavailable,
    verify_restore_anchor,
    archive_entry,
    archived_reconciliation,
    check_released_records,
    configure_journal,
    confirmed_cut_sha256,
    iter_archive_cuts,
    journal,
    journal_control_present,
    journal_path,
    journal_prefix_sha256,
    journal_watermark,
    latest_archive_cut,
    needs_release_record,
    offline_cut,
    prior_reconciliation,
    read_writer_identity,
    valid_digest,
    valid_writer_identity,
    validate_recovery_result,
    validate_released_evidence,
)
from .runtime_control import RuntimeControlError, runtime_lock
from .shared_sessions import WRITER_RECORD, configured_attachments, configured_sessions, shared_session_writer

SQLITE_SUFFIXES = (".sqlite", ".sqlite3", ".db")


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sync_directory(path):
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def write_json(path, value):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        stream.write(encode(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    try:
        temporary.replace(path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def inspect_sqlite(path, *, immutable=False):
    mode = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    with closing(sqlite3.connect(path.resolve().as_uri() + mode, uri=True)) as db:
        if db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
            raise ValueError(f"SQLite integrity_check failed for {path.name}")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError(f"SQLite foreign_key_check failed for {path.name}")


def collect_shared_references(path, references):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        table = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='shared_object_ref'")
        if table.fetchone() is None:
            return
        for collection, sha, size in db.execute("SELECT collection,digest,size FROM shared_object_ref"):
            if (
                collection not in ("blob", "creative_blob") or not valid_digest(sha)
                or type(size) is not int or size < 0 or references.get(sha, size) != size
            ):
                raise ValueError(f"Invalid shared object reference in {path.name}: {sha}")
            references[sha] = size


def check_legacy_references(archive, tree):
    """Verify imported originals against the archived database, without its old source."""
    database = tree.get("operations/accounts.sqlite3")
    if database is None:
        return
    path = archive_entry(archive, f"objects/{database}")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='legacy_batch'").fetchone():
            return
        for batch, manifest, cursor in db.execute("SELECT id,manifest,cursor FROM legacy_batch"):
            for _, sha, size in indexed_files(db, batch, manifest, cursor):
                if (
                    not valid_digest(sha)
                    or tree.get(f"operations/legacy-blobs/{sha}") != sha
                    or archive_entry(archive, f"objects/{sha}").stat().st_size != size
                ):
                    raise ValueError("Missing or inconsistent legacy original in recovery archive")


def raise_scan_error(error):
    # os.walk ignores unreadable subtrees unless an error callback is provided.
    raise error


def _private_recovery_path(relative: Path) -> bool:
    """Keep authentication material and unfinished SMS writes out of restored work."""
    parts = tuple(part.casefold().rstrip(" .") for part in relative.parts)
    if parts[0] == "dsh":
        return parts[2:3] in (("bindings",), ("authorized-bindings.json",))
    if parts[0] not in {"operations", "outputs"} or len(parts) < 2:
        return False
    if parts[1] in {"bindings", "authorized-bindings.json"}:
        return True
    if parts[0] == "operations":
        if parts[1] == "skills-flow-grants" or parts[1:3] == ("editorial", "grants.json"):
            return True
        if parts[-1].endswith(".tmp") and (
            (len(parts) == 4 and parts[1] == "editorial-flow")
            or (len(parts) == 3 and parts[1] in {"flow-schedules", "editorial"})
        ):
            return True
    if parts[0] == "outputs" and parts[1] in {"_login", "_debug", "_profile_build", "_publish.log"}:
        return True
    if parts[:2] == ("outputs", "_publish") and len(parts) == 3:
        return parts[-1].endswith((".code", ".tmp"))
    # queue_publish_sms writes an anonymous .tmp beside sms.code before renaming.
    return (len(parts) == 5 and parts[2] == "operations"
            and parts[:2] in {("outputs", "_publish"), ("operations", "publication-calendar"),
                              ("operations", "skill-effects")}
            and (parts[-1] == "sms.code" or parts[-1].endswith(".tmp")))


def inventory(root):
    excluded = {CONTROL, "bindings", "authorized-bindings.json"}
    for folder, directories, filenames in os.walk(root, onerror=raise_scan_error):
        directory = Path(folder)
        if directory == root:
            directories[:] = [name for name in directories if name not in excluded]
        directories.sort()
        for name in sorted(directories + filenames):
            if (directory == root and name in excluded) or name.endswith(".lock"):
                continue
            item = directory / name
            mode = item.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise ValueError(f"Recovery inputs cannot contain symlinks: {item.relative_to(root)}")
            database, _, suffix = name.rpartition("-")
            if suffix in ("wal", "shm", "journal") and database.endswith(SQLITE_SUFFIXES):
                continue
            if stat.S_ISREG(mode):
                yield item.relative_to(root), item


def store_object(archive, source, *, relative=None):
    objects = archive_entry(archive, "objects")
    objects.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=objects) as folder:
        copy = Path(folder) / "data"
        if isinstance(source, bytes):
            copy.write_bytes(source)
        elif source.suffix in SQLITE_SUFFIXES:
            with (
                closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db,
                closing(sqlite3.connect(copy)) as backup,
            ):
                db.backup(backup)
            inspect_sqlite(copy)
        else:
            shutil.copyfile(source, copy)
        if relative is not None and detach_access(relative, copy):
            inspect_sqlite(copy)
        sha = digest(copy)
        target = archive_entry(archive, f"objects/{sha}")
        if target.exists():
            if digest(target) != sha:
                raise ValueError(f"Archive object corrupted: {sha}")
        else:
            copy.chmod(0o600)
            with copy.open("rb") as stream:
                os.fsync(stream.fileno())
            copy.replace(target)
            sync_directory(objects)
    return sha


def snapshot_shared_objects(archive, current, references):
    if not references:
        return
    try:
        mount = shared_objects.mounted()
    except HTTPException as error:
        raise ValueError(f"Shared object directory: {error.detail}") from error
    if mount is None:
        raise ValueError("Shared object directory is required by the archived databases")
    for sha, size in references.items():
        try:
            content = mount.read(sha, size)
        except HTTPException as error:
            raise ValueError(f"Shared object {sha}: {error.detail}") from error
        current[f"shared-objects/{sha}"] = store_object(archive, content)


def require_independent_shared_directory(path):
    configured = os.environ.get("SUPERMARKETING_SHARED_OBJECT_DIR")
    if configured and Path(configured).is_absolute():
        mount = Path(configured).resolve()
        if path.is_relative_to(mount) or mount.is_relative_to(path):
            raise ValueError("Recovery paths must be independent of the configured shared object directory")


def outputs_root_identity(root):
    try:
        info = root.stat()
    except FileNotFoundError:
        raise ValueError(f"Recovery outputs directory is unavailable: {root}") from None
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Recovery outputs directory is unavailable: {root}")
    return [info.st_dev, info.st_ino]


class RestoredOutputsUnavailable(ValueError):
    def __init__(self):
        super().__init__("恢复实例的产物目录暂不可用，请接回原目录后重试。")


def require_restored_outputs(operations, outputs):
    try:
        verify_restore_anchor(operations)
    except RestoredControlsUnavailable:
        raise RestoredOutputsUnavailable() from None
    origin = operations / CONTROL / "restore-origin.json"
    try:
        record = origin.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    except OSError:
        raise RestoredOutputsUnavailable() from None
    try:
        expected = json.loads(record).get("outputsRootIdentity")
        if expected is not None and outputs_root_identity(outputs) != expected:
            raise ValueError("restored output root changed")
    except (AttributeError, ValueError, OSError):
        raise RestoredOutputsUnavailable() from None


def load_chain(archive, through=None, *, require_no_outputs=False):
    tree = {}
    raw = None
    for raw in iter_archive_cuts(archive):
        sequence = raw["sequence"]
        for name in raw["remove"]:
            del tree[name]
        root_identity = raw.get("outputsRootIdentity")
        if root_identity is not None and (
            not isinstance(root_identity, list) or len(root_identity) != 2
            or any(type(part) is not int or part < 0 for part in root_identity)
        ):
            raise ValueError(f"Invalid outputs directory identity at cut {sequence}")
        if require_no_outputs and (
            root_identity is not None or any(name.startswith("outputs/") for name in raw["put"])
        ):
            raise ValueError("Recovery archive contains outputs; supply the source outputs directory")
        tree.update(raw["put"])
        if hashlib.sha256(encode(tree).encode()).hexdigest() != raw["treeSha256"]:
            raise ValueError(f"Recovery manifest mismatch at {sequence}")
        if sequence == through:
            return raw, tree
    if through is not None:
        raise ValueError("Requested recovery watermark is unavailable")
    return raw, tree


def snapshot(archive, runtime, operations, seal=False, outputs=None):
    archive, runtime, operations = (
        Path(path).resolve() for path in (archive, runtime, operations)
    )
    verify_restore_anchor(operations, runtime=runtime)
    session_root = configured_sessions()
    attachment_root = configured_attachments(session_root)
    sources = {"operations": operations, "dsh/sessions": session_root or runtime / "dsh" / "sessions"}
    attachments = attachment_root or runtime / "dsh" / "attachments"
    if attachment_root is not None or attachments.is_dir():
        sources["dsh/attachments"] = attachments
    restored_outputs_default = outputs is None and (operations / CONTROL / "restore-origin.json").is_file()
    if restored_outputs_default:
        outputs = runtime / "outputs"
    if outputs is not None:
        sources["outputs"] = Path(outputs).resolve()
    if any(
        archive.is_relative_to(root) or root.is_relative_to(archive)
        for root in (runtime, *sources.values())
    ):
        raise ValueError("Recovery archive must be independent of both source roots")
    for label, root in sources.items():
        if label == "outputs" or root.is_dir():
            continue
        if label == "dsh/sessions" and session_root is None:
            raise ValueError(
                f"找不到本机 DSH 会话目录 {root}。请核对 --runtime-dir、原挂载和 SUPERMARKETING_DSH_SESSION_DIR。"
                "有过会话或无法确认时，请先找回原目录。仅确认旧实例从未建过会话且使用本机存储后，"
                "才可由管理员在原 dsh 目录内初始化空 sessions 目录，再重试快照。"
            )
        raise ValueError(f"备份源目录 {label} 不可用，请接回原目录后重试：{root}")
    require_independent_shared_directory(archive)
    with (
        offline_cut(operations), runtime_lock(runtime),
        shared_session_writer(session_root, "backup"), shared_session_writer(attachment_root, "backup-attachments"),
    ):
        output_root = sources.get("outputs")
        root_identity = outputs_root_identity(output_root) if output_root is not None else None
        archive.mkdir(mode=0o700, parents=True, exist_ok=True)
        cuts = archive_entry(archive, "cuts")
        cuts.mkdir(mode=0o700, exist_ok=True)
        previous, tree = load_chain(archive, require_no_outputs=outputs is None)
        control = operations / CONTROL
        prior_origin = control / "restore-origin.json"
        origin = read_json(prior_origin) if prior_origin.is_file() else {}
        writer_path = control / "writer-id"
        local_writer = writer_path.read_text().strip() if writer_path.is_file() else None
        expected_root = (
            previous.get("outputsRootIdentity")
            if previous and previous["writer"] == local_writer
            else None
        )
        if expected_root is None:
            expected_root = origin.get("outputsRootIdentity")
        if expected_root is not None and root_identity != expected_root:
            raise ValueError("Recovery outputs directory identity changed; reconnect the original directory")
        path = configure_journal(
            operations, archive, initialize=previous is None and not writer_path.exists()
        )
        if not writer_path.exists():
            writer_path.write_text(uuid4().hex, encoding="ascii")
        writer = writer_path.read_text().strip()
        if previous is None:
            # A durable cut must never outlive an uncommitted initial journal owner.
            with journal(path) as db:
                journal_watermark(db, 0)
                db.execute("INSERT OR IGNORE INTO journal_owner VALUES(1,?,0)", (writer,))
        with journal(path) as db:
            expected = (previous or {}).get("calendarSuppressionSeq")
            owner = db.execute("SELECT writer FROM journal_owner WHERE singleton=1").fetchone()
            if owner is None or owner["writer"] != writer:
                raise ValueError("This archive no longer accepts cuts from this source")
            calendar_stop_journal.watermark(db, expected or 0, required=expected is not None)
            # Persist the schema before writing a manifest that requires its coverage.
            calendar_stop_journal.ensure_schema(db)
        with journal(path) as db:
            upper = journal_watermark(
                db, previous["externalIntentSeq"] if previous else 0, cut=previous
            )
            calendar_upper = calendar_stop_journal.watermark(db, expected or 0, required=True)
            owner = db.execute(
                "SELECT writer,sealed FROM journal_owner WHERE singleton=1"
            ).fetchone()
            if owner is None or owner["writer"] != writer:
                raise ValueError("This archive no longer accepts cuts from this source")
            hold_path = control / "hold.json"
            if hold_path.exists():
                hold = read_json(hold_path)
                if (
                    not seal or not isinstance(hold, dict)
                    or hold.get("sourceSealed") is not True
                    or previous is None or type(hold.get("watermark")) is not int
                    or hold["watermark"] != previous["sequence"]
                    or previous["writer"] != writer or previous["externalIntentSeq"] != upper
                    or ("calendarSuppressionSeq" in previous and previous["calendarSuppressionSeq"] != calendar_upper)
                ):
                    raise ValueError("This archive no longer accepts cuts from this source")
                archived_reconciliation(archive, previous, db)
                if not owner["sealed"]:
                    db.execute("UPDATE journal_owner SET sealed=1 WHERE singleton=1")
                return previous
            if owner["sealed"]:
                raise ValueError("This archive no longer accepts cuts from this source")
            restored_writer = needs_release_record(control, previous, writer)
            released = validate_released_evidence(db, control, upper, require_release=True) if restored_writer else {}
            history = prior_reconciliation(archive, control, db)
            if history.keys() & released.keys():
                raise ValueError("Archived reconciliation overlaps the current release window")
            history.update(released)
            current = {}
            references = {}
            for label, root in sources.items():
                for relative, item in inventory(root):
                    if _private_recovery_path(Path(label) / relative):
                        continue
                    if label in ("dsh/sessions", "dsh/attachments") and len(relative.parts) == 1 and (
                        relative.name == WRITER_RECORD
                        or (relative.name.startswith(".supermarketing-session-writer-") and relative.suffix == ".tmp")
                        or re.fullmatch(r"\.supermarketing-session-writer-[0-9a-f]{32}\.retired", relative.name)
                    ):
                        continue
                    sha = store_object(archive, item, relative=Path(label) / relative)
                    current[f"{label}/{relative.as_posix()}"] = sha
                    if label == "operations" and item.suffix in SQLITE_SUFFIXES:
                        collect_shared_references(archive_entry(archive, f"objects/{sha}"), references)
            if output_root is not None and outputs_root_identity(output_root) != root_identity:
                raise ValueError("Recovery outputs directory identity changed during snapshot")
            if expected_root is None:
                old_outputs = {name: sha for name, sha in tree.items() if name.startswith("outputs/")}
                if old_outputs and not any(current.get(name) == sha for name, sha in old_outputs.items()):
                    raise ValueError("Recovery outputs directory has no matching original from the legacy cut")
            check_legacy_references(archive, current)
            snapshot_shared_objects(archive, current, references)
            number = previous["sequence"] + 1 if previous else 1
            origins = origin.get("sourceOperations", [])
            cut = {
                "sequence": number,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "parent": digest(cuts / f"{number - 1:08d}.json") if previous else None,
                "externalIntentSeq": upper,
                "externalIntentSha256": journal_prefix_sha256(db, upper),
                "calendarSuppressionSeq": calendar_upper,
                "writer": writer,
                "sourceOperations": list(dict.fromkeys((str(operations), *origins))),
                "put": {
                    name: sha for name, sha in current.items() if tree.get(name) != sha
                },
                "remove": sorted(tree.keys() - current.keys()),
                "treeSha256": hashlib.sha256(encode(current).encode()).hexdigest(),
            }
            if root_identity is not None and (
                not restored_outputs_default
                or any(name.startswith("outputs/") for name in current)
                or (previous and previous.get("outputsRootIdentity") is not None)
            ):
                cut["outputsRootIdentity"] = root_identity
            if history:
                with tempfile.TemporaryDirectory(dir=archive) as temporary:
                    proof = Path(temporary) / "reconciliation.json"
                    write_json(proof, history)
                    cut["reconciliationSha256"] = store_object(archive, proof)
            write_json(cuts / f"{number:08d}.json", cut)
            sync_directory(archive)
            if seal:
                db.execute("UPDATE journal_owner SET sealed=1 WHERE singleton=1")
                write_json(
                    hold_path,
                    {"watermark": number, "sourceSealed": True},
                )
    return cut


def sync_restored_tree(root):
    """Flush staged data and directory entries before publishing the restore."""
    for folder, _, filenames in os.walk(root, topdown=False, onerror=raise_scan_error):
        directory = Path(folder)
        for name in filenames:
            with (directory / name).open("rb") as stream:
                os.fsync(stream.fileno())
        sync_directory(directory)


def archive_restore_inputs(archive, through, expected_cut_sha256=None, *, include_latest=False):
    if expected_cut_sha256 is not None and not valid_digest(expected_cut_sha256):
        raise ValueError("Expected recovery cut digest must be a lowercase SHA-256")
    latest, tree = load_chain(archive)
    latest_tree = tree
    if latest is None:
        raise ValueError("Recovery archive contains no common watermark")
    cut = latest
    if through is not None and through != latest["sequence"]:
        cut, tree = load_chain(archive, through)
    if expected_cut_sha256 is not None and confirmed_cut_sha256(cut) != expected_cut_sha256:
        raise ValueError("Recovery cut does not match the expected digest")
    path = archive_entry(archive, "dispatch-journal.sqlite3")
    if not path.is_file():
        raise ValueError("Independent dispatch journal is missing")
    with _read_only_journal(path) as db:
        journal_watermark(db, latest["externalIntentSeq"], cut=latest)
        calendar_floor = latest.get("calendarSuppressionSeq")
        calendar_stop_journal.watermark(db, calendar_floor or 0, required=calendar_floor is not None)
        owner = db.execute("SELECT 1 FROM journal_owner WHERE singleton=1").fetchone()
        if owner is None:
            raise ValueError("Independent dispatch journal has no owner")
        archived_reconciliation(archive, cut, db)
    return (cut, tree, latest_tree) if include_latest else (cut, tree)


def restored_json_evidence(operations, paths):
    """Read original records from the pinned cut, without opening any source directory."""
    if not verify_restore_anchor(operations):
        raise ValueError("Missing restore anchor")
    binding = read_json(operations / CONTROL / "restore-origin.json")["archiveCut"]
    journal_file = journal_path(operations)
    if not journal_file:
        raise ValueError("Missing independent journal")
    archive = journal_file.parent
    cut, tree = archive_restore_inputs(archive, binding["watermark"], binding["sha256"])
    records = []
    for path in paths:
        name = "operations/" + path.relative_to(operations).as_posix()
        sha = tree.get(name)
        if not valid_digest(sha):
            raise ValueError("Missing archived evidence")
        data = archive_entry(archive, f"objects/{sha}").read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("Archived evidence does not match the confirmed cut")
        records.append(json.loads(data))
    return cut["sourceOperations"], records


def check_archive_tree(archive, tree, *, stage=None):
    databases = 0
    references = {}
    shared_sizes = {}
    for name, sha in tree.items():
        relative = Path(name)
        shared = name == f"shared-objects/{sha}"
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or CONTROL in relative.parts
            or (not shared and not name.startswith(
                ("operations/", "dsh/sessions/", "dsh/attachments/", "outputs/")
            ))
            or not valid_digest(sha)
        ):
            raise ValueError(f"Invalid recovery path or digest: {name}")
        archived = archive_entry(archive, f"objects/{sha}")
        if not archived.is_file():
            raise ValueError(f"Archive object is unavailable: {name}")
        # Historical cuts still require full digest verification. Never stage their
        # credentials, even briefly, and never rewrite the caller's original cut.
        if _private_recovery_path(relative):
            if digest(archived) != sha:
                raise ValueError(f"Archived bytes do not match manifest: {name}")
            continue
        checked = archived
        if stage is not None:
            checked = stage / relative
            checked.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(archived, checked)
            checked.chmod(0o600)
        if digest(checked) != sha:
            label = "Restored" if stage is not None else "Archived"
            raise ValueError(f"{label} bytes do not match manifest: {name}")
        if stage is not None:
            # Old cuts retain their original digests and may contain live grants.
            detach_access(relative, checked)
        if shared:
            shared_sizes[sha] = checked.stat().st_size
        elif relative.suffix in SQLITE_SUFFIXES:
            inspect_sqlite(checked, immutable=stage is None)
            databases += 1
            if relative.parts[0] == "operations":
                collect_shared_references(checked, references)
    check_legacy_references(archive, tree)
    if references != shared_sizes:
        raise ValueError("Restored shared objects do not match the database references")
    return databases


def verify_archive(archive, through=None, *, expected_cut_sha256=None):
    start = time.monotonic()
    archive = Path(archive).resolve()
    from . import idea_recovery

    cut, tree, latest = archive_restore_inputs(archive, through, expected_cut_sha256, include_latest=True)
    databases = check_archive_tree(archive, tree)
    ideas = idea_recovery.project(archive, tree, latest)
    return {
        **({"ideaProjection": ideas} if ideas else {}),
        "watermark": cut["sequence"],
        "treeSha256": cut["treeSha256"],
        "cutSha256": confirmed_cut_sha256(cut),
        "externalIntentSeq": cut["externalIntentSeq"],
        "verifiedFiles": len(tree),
        "verifiedDatabases": databases,
        "elapsedSeconds": round(time.monotonic() - start, 3),
        "readOnly": True,
    }


def restore(archive, target, through=None, *, expected_cut_sha256=None):
    start = time.monotonic()
    archive, target = (Path(path).resolve() for path in (archive, target))
    if (
        target.exists()
        or target.is_relative_to(archive)
        or archive.is_relative_to(target)
    ):
        raise ValueError("Restore target must be a fresh independent directory")
    require_independent_shared_directory(target)
    from . import idea_recovery

    cut, tree, latest = archive_restore_inputs(archive, through, expected_cut_sha256, include_latest=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "restored"
        control = stage / "operations" / CONTROL
        control.mkdir(mode=0o700, parents=True)
        write_json(
            control / "hold.json",
            {
                "watermark": cut["sequence"],
                "externalIntentSeq": cut["externalIntentSeq"],
                "sourceWriter": cut["writer"],
            },
        )
        configure_journal(stage / "operations", archive)
        (control / "writer-id").write_text(uuid4().hex, encoding="ascii")
        (stage / "dsh" / "sessions").mkdir(parents=True)
        (stage / "outputs").mkdir(mode=0o700)
        write_json(
            control / "restore-origin.json",
            {"sourceOperations": cut["sourceOperations"],
             "ideaEvidence": idea_recovery.evidence(latest),
             "archiveCut": {"watermark": cut["sequence"], "sha256": confirmed_cut_sha256(cut)},
             "outputsRootIdentity": outputs_root_identity(stage / "outputs")},
        )
        write_json(stage / RESTORE_ANCHOR, {
            "originSha256": digest(control / "restore-origin.json"),
        })
        db_count = check_archive_tree(archive, tree, stage=stage)
        ideas = idea_recovery.project(archive, tree, latest, stage=stage)
        sync_restored_tree(stage)
        stage.rename(target)
        sync_directory(target.parent)
    return {
        "watermark": cut["sequence"],
        "treeSha256": cut["treeSha256"],
        "cutSha256": confirmed_cut_sha256(cut),
        "verifiedFiles": len(tree),
        "verifiedDatabases": db_count,
        **({"ideaProjection": ideas} if ideas else {}),
        "elapsedSeconds": round(time.monotonic() - start, 3),
        "dispatchFrozen": True,
    }


def project_calendar(operations, archive, db, hold, calendar_floor):
    from .scheduled_effects import project_recovered_calendar

    cut, _ = load_chain(archive, hold["watermark"])
    stops = calendar_stop_journal.records(db, calendar_floor or 0, required=calendar_floor is not None)
    project_recovered_calendar(operations, stops, legacy_cut="calendarSuppressionSeq" not in cut)


def verify_shared_mount_for_release(archive, watermark):
    _, tree = load_chain(archive, watermark)
    objects = []
    for name, sha in tree.items():
        if name.startswith("shared-objects/"):
            if not valid_digest(sha) or name != f"shared-objects/{sha}":
                raise ValueError("Invalid shared object in the recovery waterline")
            objects.append(sha)
    if not objects:
        return
    try:
        mount = shared_objects.mounted()
        if mount is None:
            raise ValueError("Configure the restored shared object directory before releasing dispatch")
        for sha in objects:
            size = archive_entry(archive, f"objects/{sha}").stat().st_size
            mount.read(sha, size)
    except (HTTPException, OSError) as error:
        raise ValueError("Shared originals must be readable and verified before releasing dispatch") from error


@contextmanager
def _read_only_journal(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


def reconciliation(runtime, evidence=None, release=False, source_fence_evidence=None, *, check_only=False):
    if check_only and (release or source_fence_evidence is not None):
        raise ValueError("Evidence check cannot release dispatch or record a source fence")
    runtime = Path(runtime).resolve()
    operations = runtime / "operations"
    verify_restore_anchor(operations, runtime=runtime)
    control = operations / CONTROL
    cut_lock = nullcontext() if check_only else offline_cut(operations)
    launcher_lock = nullcontext() if check_only else runtime_lock(runtime)
    with cut_lock, launcher_lock:
        hold_path = control / "hold.json"
        release_path = control / "release.json"
        frozen = hold_path.exists()
        if check_only and (not frozen or release_path.exists()):
            raise ValueError("Evidence check requires a frozen recovery target before release")
        hold = read_json(hold_path if frozen else release_path)
        if not isinstance(hold, dict):
            raise ValueError("Invalid recovery control record")
        if hold.get("sourceSealed"):
            raise ValueError("The retired source cannot release dispatch")
        path = journal_path(operations)
        if path is None or not path.is_file():
            raise ValueError("Independent dispatch journal is missing")
        journal_scope = _read_only_journal(path) if check_only else journal(path)
        with journal_scope as db:
            latest, latest_tree = load_chain(path.parent)
            if frozen and (check_only or release):
                from . import idea_recovery

                origin = read_json(control / "restore-origin.json")
                observed = idea_recovery.evidence(latest_tree)
                if origin.get("ideaEvidence") != observed:
                    raise ValueError("恢复后选题清单或活动账本已变化，请用原水位重新恢复到新目录，核对退役和请求记录")
            minimum = hold["externalIntentSeq"]
            if latest is not None:
                minimum = max(minimum, latest["externalIntentSeq"])
            journal_seq = journal_watermark(db, minimum, cut=latest)
            calendar_floor = (latest or {}).get("calendarSuppressionSeq")
            calendar_stop_journal.watermark(db, calendar_floor or 0, required=calendar_floor is not None)
            prior_reconciliation(path.parent, control, db)
            if not frozen:
                saved = validate_released_evidence(db, control, journal_seq, require_release=True)
                if evidence is not None:
                    entries = read_json(Path(evidence))
                    if not isinstance(entries, list) or any(
                        not isinstance(entry, dict) or type(entry.get("seq")) is not int
                        or saved.get(str(entry["seq"])) != entry for entry in entries
                    ):
                        raise ValueError("A completed recovery release cannot accept different evidence")
                if source_fence_evidence is not None and (
                    Path(source_fence_evidence).read_text(encoding="utf-8").strip() != hold.get("sourceFenceEvidence")
                ):
                    raise ValueError("A completed recovery release cannot accept a different source fence")
                writer = (control / "writer-id").read_text().strip()
                owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
                if owner is None or owner["writer"] != writer or owner["sealed"]:
                    raise ValueError("This source lineage has already transferred dispatch to another target")
                if hold.get("calendarProjection") is not True:
                    project_calendar(operations, path.parent, db, hold, calendar_floor)
                    write_json(release_path, {**hold, "calendarProjection": True})
                return {
                    "watermark": hold["watermark"], "pending": [], "reconciled": hold["reconciled"],
                    "dispatchFrozen": False,
                }
            if check_only or evidence is not None or release:
                writer = read_writer_identity(control)
                owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
                if owner is None or owner["writer"] not in (writer, hold["sourceWriter"]):
                    raise ValueError("This source lineage has already transferred dispatch to another target")
            pending = [
                {**dict(row), "descriptor": json.loads(row["descriptor"])}
                for row in db.execute(
                    "SELECT * FROM intents WHERE seq>? ORDER BY seq",
                    (hold["externalIntentSeq"],),
                )
            ]
            record_path = control / "reconciliation.json"
            recorded = read_json(record_path) if record_path.is_file() else {}
            requests = {str(row["seq"]): row for row in pending}
            if any(
                key not in requests or requests[key]["request"] != entry["request"]
                for key, entry in recorded.items()
            ):
                raise ValueError(
                    "Independent dispatch journal conflicts with reconciliation evidence"
                )
            for key, entry in recorded.items():
                validate_recovery_result(requests[key], entry)
            prior_records = recorded.copy() if check_only else None
            if evidence is not None:
                index = {row["seq"]: row for row in pending}
                entries = read_json(Path(evidence))
                if not isinstance(entries, list):
                    raise ValueError(
                        "Reconciliation evidence must contain a list of original results"
                    )
                for entry in entries:
                    if not isinstance(entry, dict):
                        raise ValueError("Invalid reconciliation evidence entry")
                    seq = entry.get("seq")
                    row = index.get(seq) if type(seq) is int else None
                    validate_recovery_result(row, entry)
                    key = str(row["seq"])
                    if key in recorded and recorded[key] != entry:
                        raise ValueError(
                            "An existing reconciliation record cannot be overwritten"
                        )
                    recorded[key] = entry
                if not check_only:
                    write_json(record_path, recorded)
            remaining = [row for row in pending if str(row["seq"]) not in recorded]
            if check_only:
                persisted = read_json(record_path) if record_path.is_file() else {}
                if persisted != prior_records or not hold_path.is_file() or read_json(hold_path) != hold or release_path.exists():
                    raise ValueError("Recovery state changed while checking evidence; retry the check")
                return {
                    "watermark": hold["watermark"], "pending": remaining,
                    "reconciled": len(prior_records), "wouldReconcile": len(recorded),
                    "dispatchFrozen": True, "evidenceComplete": not remaining, "checkOnly": True,
                }
            if release:
                source_fence = None
                if source_fence_evidence is not None:
                    source_fence = (
                        Path(source_fence_evidence).read_text(encoding="utf-8").strip()
                    )
                    if not source_fence:
                        raise ValueError("Source fence evidence is empty")
                if (
                    not owner["sealed"]
                    and owner["writer"] != writer
                    and not source_fence
                ):
                    raise ValueError(
                        "Independent journal must be sealed at the source or have verified source fence evidence"
                    )
                if remaining:
                    raise ValueError(
                        f"{len(remaining)} original operations still require evidence"
                    )
                verify_shared_mount_for_release(path.parent, hold["watermark"])
                project_calendar(operations, path.parent, db, hold, calendar_floor)
                release_scope = {
                    "watermark": hold["watermark"],
                    "externalIntentSeq": hold["externalIntentSeq"],
                    "reconciled": len(recorded),
                }
                if release_path.is_file():
                    prepared = read_json(release_path)
                    if not isinstance(prepared, dict) or any(
                        type(prepared.get(key)) is not type(value) or prepared[key] != value
                        for key, value in release_scope.items()
                    ):
                        raise ValueError("Existing release record does not match the original reconciliation")
                    recorded_fence = prepared.get("sourceFenceEvidence")
                    if (
                        (recorded_fence is not None and (
                            not isinstance(recorded_fence, str) or not recorded_fence.strip()
                        ))
                        or not isinstance(prepared.get("releasedAt"), str) or not prepared["releasedAt"].strip()
                        or (source_fence is not None and recorded_fence != source_fence)
                    ):
                        raise ValueError("Existing release record conflicts with the original source fence")
                    if prepared.get("calendarProjection") is not True:
                        write_json(release_path, {**prepared, "calendarProjection": True})
                else:
                    if owner["writer"] == writer:
                        raise ValueError("Transferred ownership requires the original release record")
                    write_json(
                        release_path,
                        {
                            **release_scope,
                            "calendarProjection": True,
                            "sourceFenceEvidence": source_fence,
                            "releasedAt": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                if owner["writer"] != writer:
                    db.execute(
                        "UPDATE journal_owner SET writer=?,sealed=0 WHERE singleton=1",
                        (writer,),
                    )
        if release:
            hold_path.unlink()
            sync_directory(control)
    return {
        "watermark": hold["watermark"],
        "pending": remaining,
        "reconciled": len(recorded),
        "dispatchFrozen": not release,
    }


def cli(argv, runtime, operations, outputs):
    parser = argparse.ArgumentParser(prog="supermarketing recovery")
    commands = parser.add_subparsers(dest="action", required=True)
    writer = commands.add_parser("writer", help="检查共享写者，仅在原端及子进程已停后归档原记录")
    writer.add_argument("store", choices=("sessions", "attachments"))
    writer.add_argument("--retire-stopped-owner", metavar="OWNER", help="确认原端已停，按原写者编号归档")
    capture = commands.add_parser("snapshot")
    capture.add_argument("--archive", type=Path, required=True)
    capture.add_argument("--seal-source", action="store_true")
    apply = commands.add_parser("restore")
    apply.add_argument("--archive", type=Path, required=True)
    apply.add_argument("--target", type=Path, required=True)
    apply.add_argument("--through", type=int)
    apply.add_argument("--expected-cut-sha256", help="Require the confirmed cut digest from a trusted receipt")
    verify = commands.add_parser("verify-archive", help="Check a recovery archive before restoring a target")
    verify.add_argument("--archive", type=Path, required=True)
    verify.add_argument("--through", type=int)
    verify.add_argument("--expected-cut-sha256", help="Require the confirmed cut digest from a trusted receipt")
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("--evidence", type=Path)
    mode = reconcile.add_mutually_exclusive_group()
    mode.add_argument("--release", action="store_true")
    mode.add_argument("--check", action="store_true", help="Validate evidence without recording it")
    reconcile.add_argument("--source-fence-evidence", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "writer":
            from .shared_sessions import inspect_writer

            result = inspect_writer(args.store, args.retire_stopped_owner)
        elif args.action == "snapshot":
            cut = snapshot(args.archive, runtime, operations, args.seal_source, outputs)
            result = {
                "watermark": cut["sequence"],
                "treeSha256": cut["treeSha256"],
                "externalIntentSeq": cut["externalIntentSeq"],
                "cutSha256": confirmed_cut_sha256(cut),
                "updatedFiles": len(cut["put"]),
                "removedFiles": len(cut["remove"]),
            }
        elif args.action == "restore":
            result = restore(args.archive, args.target, args.through, expected_cut_sha256=args.expected_cut_sha256)
        elif args.action == "verify-archive":
            result = verify_archive(args.archive, args.through, expected_cut_sha256=args.expected_cut_sha256)
        else:
            result = reconciliation(
                runtime, args.evidence, args.release, args.source_fence_evidence, check_only=args.check
            )
    except (OSError, RuntimeControlError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
    print(encode(result))
    return 0


def calendar_read_only_reason(operations):
    """Read the local hold and shared owner without projecting recovery records."""
    control = Path(operations) / CONTROL
    try:
        verify_restore_anchor(operations)
    except RestoredControlsUnavailable:
        return "unavailable"
    unavailable = None
    try:
        hold_path = control / "hold.json"
        if (journal_control_present(control) or hold_path.exists()
                or os.environ.get("SUPERMARKETING_RECOVERY_JOURNAL")):
            unavailable = "unavailable"
        hold = read_json(hold_path) if hold_path.is_file() else {}
        if not isinstance(hold, dict):
            return unavailable
        if hold.get("sourceSealed") is True:
            return "source_sealed"
        source_writer = hold.get("sourceWriter")
        if valid_writer_identity(source_writer) and not (control / "release.json").exists():
            # An unreleased restore can use its existing manual calendar paths.
            unavailable = None
        path = journal_path(operations)
        if path is None or not path.is_file():
            return unavailable
        writer = read_writer_identity(control)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
        if owner is None or not valid_writer_identity(owner[0]) or owner[1] not in (0, 1):
            return unavailable
        if owner[0] == writer:
            if owner[1]:
                return "source_sealed"
            if not (control / "release.json").is_file() and needs_release_record(
                control, latest_archive_cut(path.parent), writer,
            ):
                return "unavailable"
            return None
        if owner[0] == source_writer:
            return None
        return "writer_transferred"
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return unavailable


def _recovery_projection(operations, includes, *, evidence_fields=False, scoped_rows=None):
    control = Path(operations) / CONTROL
    hold_path = control / "hold.json"
    release_path = control / "release.json"
    record_path = control / "reconciliation.json"
    intents = []
    watermark = None
    try:
        verify_restore_anchor(operations)
        frozen = hold_path.exists()
        if not frozen and not release_path.exists() and not (control / "restore-origin.json").exists():
            path = journal_path(operations)
            if path is None:
                if journal_control_present(control):
                    raise ValueError("Independent dispatch journal is missing")
                return None
            latest = latest_archive_cut(path.parent)
            if latest is None or not needs_release_record(control, latest, read_writer_identity(control)):
                return None
            watermark = latest["sequence"]
            raise ValueError("Reconciliation evidence requires the original release record")
        cut = read_json(hold_path if frozen else release_path)
        if not isinstance(cut, dict) or type(cut.get("watermark")) is not int or cut["watermark"] < 1:
            raise ValueError("Invalid recovery control watermark")
        watermark = cut["watermark"]
        if "sourceSealed" in cut:
            if not frozen or cut["sourceSealed"] is not True:
                raise ValueError("Invalid sealed source hold")
            return {
                "watermark": watermark,
                "frozen": True,
                "originalRequests": [],
                "journalUnavailable": False,
                "phase": "source_sealed",
            }
        cutoff = cut["externalIntentSeq"]
        if type(cutoff) is not int or cutoff < 0 or (
            frozen and not valid_writer_identity(cut.get("sourceWriter"))
        ):
            raise ValueError("Invalid recovery control scope")
        records = read_json(record_path) if record_path.is_file() else {}
        if not isinstance(records, dict):
            raise ValueError("Invalid reconciliation evidence")
        path = journal_path(operations)
        if path is None or not path.is_file():
            raise ValueError("Independent dispatch journal is missing")
        writer = read_writer_identity(control)
        latest, _ = load_chain(path.parent)
        minimum = cutoff
        if latest is not None:
            minimum = max(minimum, latest["externalIntentSeq"])
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            journal_seq = journal_watermark(db, minimum, cut=latest)
            if latest is not None and "calendarSuppressionSeq" in latest:
                calendar_stop_journal.watermark(db, latest["calendarSuppressionSeq"], required=True)
            if not frozen:
                check_released_records(cut, records, journal_seq)
            history = prior_reconciliation(path.parent, control, db)
            owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
            if owner is None or not valid_writer_identity(owner["writer"]):
                raise ValueError("Independent dispatch journal owner is missing or invalid")
            source_writer = cut.get("sourceWriter") if frozen else None
            transferred = (
                owner["writer"] != source_writer
                and (owner["writer"] != writer or owner["sealed"])
            )
            can_prepare = (
                evidence_fields and frozen and not release_path.exists()
                and owner["writer"] == source_writer
            )
            lower = min(map(int, history)) - 1 if history else cutoff
            pending = list(db.execute(
                "SELECT seq,kind,request,descriptor FROM intents WHERE seq>? ORDER BY seq",
                (lower,),
            ))
            requests = {str(seq): request for seq, _, request, _ in pending if seq > cutoff}
            if any(requests.get(key) != entry["request"] for key, entry in records.items()):
                raise ValueError("Independent dispatch journal conflicts with reconciliation evidence")
            for seq, kind, request, raw in pending:
                historical = history.get(str(seq))
                if (seq <= cutoff and historical is None) or (
                    seq > cutoff and not frozen and str(seq) not in records
                ):
                    continue
                descriptor = json.loads(raw)
                if not isinstance(descriptor, dict):
                    raise ValueError("Invalid dispatch intent descriptor")
                entry = historical or records.get(str(seq))
                if entry and not historical:
                    validate_recovery_result(
                        {"kind": kind, "request": request, "descriptor": descriptor}, entry
                    )
                if not includes(kind, request, descriptor):
                    continue
                eligible = can_prepare and seq > cutoff and entry is None
                item = {
                    "kind": kind,
                    "requestId": request,
                    "operationId": descriptor.get("operationId"),
                    "generation": descriptor.get("generation"),
                    "feeCents": descriptor.get("feeCents"),
                    "outcome": entry["outcome"] if entry else "awaiting_evidence",
                }
                if eligible:
                    item["evidenceSeq"] = seq
                if scoped_rows is not None:
                    scoped_rows[seq] = {
                        "kind": kind, "request": request, "descriptor": descriptor, "eligible": eligible,
                    }
                intents.append(item)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        if scoped_rows is not None:
            scoped_rows.clear()
        return {
            "watermark": watermark,
            "frozen": True,
            "originalRequests": [],
            "journalUnavailable": True,
            "phase": "unavailable",
        }
    return {
        "watermark": watermark,
        "frozen": frozen or transferred,
        "originalRequests": intents,
        "journalUnavailable": False,
        "phase": "writer_transferred" if transferred else ("target_frozen" if frozen else "released"),
    }


def work_recovery(operations, account, work, *, scoped_rows=None):
    return _recovery_projection(
        operations,
        lambda _kind, _request, descriptor: (
            descriptor.get("accountId") == account and descriptor.get("workId") == work
        ),
        evidence_fields=True,
        scoped_rows=scoped_rows,
    )


def account_work_recovery(operations, account, works, *, scoped_rows=None):
    return _recovery_projection(
        operations,
        lambda _kind, _request, descriptor: (
            descriptor.get("accountId") == account
            and isinstance(descriptor.get("workId"), str)
            and descriptor["workId"] in works
        ),
        evidence_fields=True,
        scoped_rows=scoped_rows,
    )


def account_recovery_batch_work_count(operations, account, works, watermark):
    rows = {}
    projection = account_work_recovery(operations, account, works, scoped_rows=rows)
    if not projection or projection["phase"] != "target_frozen" or projection["watermark"] != watermark:
        return 0
    return len({row["descriptor"]["workId"] for row in rows.values() if row["eligible"]})


def _validate_work_recovery_evidence(rows, entry):
    row = rows.get(entry["seq"])
    if not row or row["request"] != entry["request"]:
        raise HTTPException(404, "当前账号和作品中找不到该原请求。")
    if not row["eligible"]:
        raise HTTPException(409, "原请求已对账或接管状态已变更，请刷新。")
    entry = {**entry, "evidence": entry["evidence"].strip()}
    try:
        if len(json.dumps(entry, ensure_ascii=False, allow_nan=False).encode()) > 65536:
            raise HTTPException(422, "对账材料过大，请仅保留原请求所需回执。")
        validate_recovery_result(row, entry)
    except (TypeError, ValueError):
        raise HTTPException(422, "请提供证据说明及与原请求匹配的回执。确认取消请求须提供原取消回执。") from None
    return entry


def _prepare_recovery_evidence_batch(projection_of, watermark, entries, *, include_coverage=False):
    if len({entry["seq"] for entry in entries}) != len(entries):
        raise HTTPException(422, "同一原请求序号只能提交一次。")
    rows = {}
    projection = projection_of(rows)
    if projection and projection.get("journalUnavailable"):
        raise HTTPException(503, "独立操作日志暂不可读，请刷新原请求后重试。")
    if not projection or projection["phase"] != "target_frozen" or projection["watermark"] != watermark:
        raise HTTPException(409, "恢复水位或状态已变更，请刷新原请求。")
    result = [
        _validate_work_recovery_evidence(rows, entry)
        for entry in sorted(entries, key=lambda entry: entry["seq"])
    ]
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()) > 2 * 1024**2:
        raise HTTPException(422, "批量对账材料超过 2 MiB，请分批导出。")
    if not include_coverage:
        return result
    included = {entry["seq"] for entry in result}
    eligible = {seq: row for seq, row in rows.items() if row["eligible"]}
    missing = [
        {"requestId": row["request"], "workId": row["descriptor"]["workId"]}
        for seq, row in sorted(eligible.items()) if seq not in included
    ]
    return {
        "entries": result,
        "coverage": {"eligible": len(eligible), "missingCount": len(missing), "missing": missing[:20]},
    }


def prepare_work_recovery_evidence_batch(operations, account, work, watermark, entries):
    """Validate a scoped export without changing recovery or dispatch state."""
    return _prepare_recovery_evidence_batch(
        lambda rows: work_recovery(operations, account, work, scoped_rows=rows), watermark, entries,
    )


def prepare_account_recovery_evidence_batch(operations, account, works, watermark, entries, *, include_coverage=False):
    """Combine evidence from the selected account's existing works."""
    return _prepare_recovery_evidence_batch(
        lambda rows: account_work_recovery(operations, account, works, scoped_rows=rows), watermark, entries,
        include_coverage=include_coverage,
    )

def prepare_work_recovery_evidence(operations, account, work, watermark, entry):
    return prepare_work_recovery_evidence_batch(operations, account, work, watermark, [entry])


def skill_recovery(operations, kind, operation):
    projection = _recovery_projection(
        operations,
        lambda original_kind, request, descriptor: (
            original_kind == f"skill:{kind}" and request == operation
            and descriptor.get("operationId") == operation
        ),
    )
    if not projection or not projection["originalRequests"]:
        return None
    original, = projection["originalRequests"]
    return {
        "watermark": projection["watermark"],
        "dispatchFrozen": projection["frozen"],
        "requestId": original["requestId"],
        "outcome": original["outcome"],
    }
