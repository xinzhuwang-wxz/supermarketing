"""Machine-local quiescence and independent intent registration before recoverable external effects."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi import HTTPException

from .effect_recovery import CHANNEL_EFFECTS, COMMITTED_STATES, canonical, valid_cancel_receipt
from .file_lock import FileLock

CONTROL = ".recovery-control"

RESTORE_ANCHOR = ".supermarketing-restore-anchor.json"
RESTORE_ANCHOR_ENV = "SUPERMARKETING_RESTORE_ANCHOR_SHA256"


class RestoredControlsUnavailable(ValueError):
    def __init__(self):
        super().__init__("恢复实例的控制记录暂不可用，请接回原目录后重试。")


def verify_restore_anchor(operations, *, runtime=None):
    """Check the selected runtime and the owner of the operations mount."""
    try:
        requested = Path(operations)
        operations = requested.resolve()
        selected = Path(runtime or os.environ.get("SUPERMARKETING_RUNTIME_DIR") or operations.parent).resolve()
        pin = os.environ.get(RESTORE_ANCHOR_ENV)
        origin = operations / CONTROL / "restore-origin.json"
        if origin.parent.is_symlink() or origin.is_symlink():
            raise ValueError("Invalid restore origin")
        # An ambient, unanchored launcher must not mask a restored store. Check
        # both sides of a replaced operations symlink before accepting a pin.
        verified = None
        for root in dict.fromkeys((selected, requested.parent.resolve(), operations.parent)):
            anchor = root / RESTORE_ANCHOR
            if anchor.is_symlink():
                raise ValueError("Invalid restore anchor")
            try:
                raw = anchor.read_bytes()
            except FileNotFoundError:
                continue
            if operations != root / "operations" or (runtime is not None and root != selected):
                raise ValueError("Restore anchor is not for this runtime")
            info = json.loads(raw)
            if not isinstance(info, dict) or info.get("originSha256") != sha256(origin.read_bytes()).hexdigest():
                raise ValueError("Restore origin does not match the runtime anchor")
            verified = sha256(raw).hexdigest()
        if pin is not None and pin != verified:
            raise ValueError("Missing or replaced runtime anchor")
        if verified is None:
            # Cut-bound origins are created together with an anchor. Older
            # unbound origins continue to use their journal and release checks.
            try:
                record = json.loads(origin.read_bytes())
            except FileNotFoundError:
                return None
            if not isinstance(record, dict) or "archiveCut" in record:
                raise ValueError("Missing runtime anchor")
        return verified
    except (OSError, ValueError, RuntimeError):
        raise RestoredControlsUnavailable() from None



def require_dispatch(operations):
    try:
        verify_restore_anchor(operations)
    except RestoredControlsUnavailable as error:
        raise HTTPException(503, str(error)) from None
    control = Path(operations) / CONTROL
    if (control / "hold.json").exists():
        raise HTTPException(423, "恢复写屏障尚未解除；请先核对共同水位之后的原操作。")
    if (control / "restore-origin.json").exists() and not (control / "release.json").is_file():
        raise HTTPException(423, "恢复接管记录缺失，外发已暂停。")


@contextmanager
def running_writer(operations, *, retain_while_inherited=False):
    """Each active writer owns a unique kernel lock, registered under the short common gate."""
    try:
        verify_restore_anchor(operations)
    except RestoredControlsUnavailable as error:
        raise HTTPException(503, str(error)) from None
    control = Path(operations) / CONTROL
    with FileLock(control / "registration.lock"):
        lease = FileLock(control / "writers" / (uuid4().hex + ".lock"))
        lease.acquire()
    try:
        yield lease
    finally:
        try:
            verify_restore_anchor(operations)
            with FileLock(control / "registration.lock"):
                lease.close()
                # An inherited flock survives this close. Leave its pathname
                # visible until offline_cut can acquire and remove it.
                if not retain_while_inherited or lease.acquire(False):
                    lease.close()
                    lease.path.unlink(missing_ok=True)
        except RestoredControlsUnavailable:
            # The registration path can now name a replacement directory.
            # Closing the original descriptor releases this process's own lock.
            pass
        finally:
            lease.close()


@contextmanager
def offline_cut(operations):
    """Stop new writers while verifying no process still holds a registered write lease."""
    verify_restore_anchor(operations)
    control = Path(operations) / CONTROL
    with FileLock(control / "registration.lock"):
        for path in (control / "writers").glob("*.lock"):
            live = FileLock(path)
            if not live.acquire(False):
                raise ValueError(
                    "经营实例或独立作业仍持写租约；请先停止实例并排空本机作业"
                )
            live.close()
            path.unlink(missing_ok=True)
        yield


def archive_entry(archive, relative):
    """Address contained archive data without following links to source files."""
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Recovery archive entry escapes its directory")
    location = Path(archive)
    for component in relative.parts:
        location /= component
        if location.is_symlink():
            raise ValueError(f"Recovery archive cannot contain a symlink: {relative}")
    return location


def valid_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def iter_archive_cuts(archive):
    """Validate the manifest chain without rebuilding its file tree."""
    previous = None
    lower = 0
    calendar_lower = None
    intent_prefix = None
    manifests = sorted(archive_entry(archive, "cuts").glob("*.json"))
    for sequence, path in enumerate(manifests, 1):
        data = archive_entry(archive, f"cuts/{path.name}").read_bytes()
        raw = json.loads(data.decode("utf-8"))
        if (
            not isinstance(raw, dict) or path.name != f"{sequence:08d}.json"
            or type(raw.get("sequence")) is not int or raw["sequence"] != sequence
            or "parent" not in raw or raw["parent"] != previous
        ):
            raise ValueError("Recovery cut chain is incomplete")
        upper = raw.get("externalIntentSeq")
        if type(upper) is not int or upper < lower:
            raise ValueError(f"Invalid external intent watermark at cut {sequence}")
        if "externalIntentSha256" in raw or intent_prefix is not None:
            observed = raw.get("externalIntentSha256")
            if not valid_digest(observed) or (upper == lower and intent_prefix is not None and observed != intent_prefix):
                raise ValueError(f"Invalid external intent digest at cut {sequence}")
            intent_prefix = observed
        lower = upper
        if "calendarSuppressionSeq" in raw or calendar_lower is not None:
            calendar_upper = raw.get("calendarSuppressionSeq")
            if type(calendar_upper) is not int or calendar_upper < (calendar_lower or 0):
                raise ValueError(f"Invalid calendar suppression watermark at cut {sequence}")
            calendar_lower = calendar_upper
        previous = sha256(data).hexdigest()
        yield raw


def latest_archive_cut(archive):
    manifest = None
    for manifest in iter_archive_cuts(archive):
        pass
    if manifest is not None and "externalIntentSha256" not in manifest:
        from .recovery import load_chain

        # Legacy archives still use their file-tree checks without a journal digest.
        manifest, _ = load_chain(archive)
    return manifest


def confirmed_cut_sha256(cut):
    return sha256(canonical(cut).encode("utf-8")).hexdigest()


def verify_archive_cut_binding(control, archive):
    source = control / "restore-origin.json"
    if not source.is_file():
        return
    origin = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(origin, dict):
        raise ValueError("Invalid restore origin")
    if "archiveCut" not in origin:
        return
    binding = origin["archiveCut"]
    if not isinstance(binding, dict) or type(sequence := binding.get("watermark")) is not int or sequence < 1:
        raise ValueError("Invalid restored archive cut binding")
    manifest = archive_entry(archive, f"cuts/{sequence:08d}.json")
    actual = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(actual, dict) or actual.get("sequence") != sequence or confirmed_cut_sha256(actual) != binding.get("sha256"):
        raise ValueError("Independent dispatch archive does not match the restored cut")


def journal_path(operations):
    configured = os.environ.get("SUPERMARKETING_RECOVERY_JOURNAL")
    pointer = Path(operations) / CONTROL / "journal-location"
    if not configured and not pointer.is_file():
        return None
    path = Path(configured or pointer.read_text().strip()).expanduser()
    if path.is_symlink():
        raise ValueError("Recovery archive dispatch journal cannot be a symlink")
    path = path.resolve()
    verify_archive_cut_binding(Path(operations) / CONTROL, path.parent)
    return path


def valid_writer_identity(writer):
    return (
        isinstance(writer, str) and len(writer) == 32
        and all(character in "0123456789abcdef" for character in writer)
    )


def journal_control_present(control):
    for name in ("writer-id", "journal-location", "restore-origin.json", "release.json"):
        marker = control / name
        if marker.exists() or marker.is_symlink():
            return True
    return False


def needs_release_record(control, manifest, writer):
    """Recognize a restored writer from its local records or shared archive."""
    return (
        (control / "restore-origin.json").exists() or (control / "release.json").exists()
        or (manifest is not None and (
            manifest["writer"] != writer or len(manifest["sourceOperations"]) > 1
        ))
    )


def read_writer_identity(control):
    writer = (control / "writer-id").read_text(encoding="ascii").strip()
    if not valid_writer_identity(writer):
        raise ValueError("Invalid recovery writer identity")
    return writer


def configure_journal(operations, archive, *, initialize=False):
    operations = Path(operations).resolve()
    archive = Path(archive).resolve()
    target = archive_entry(archive, "dispatch-journal.sqlite3")
    old = journal_path(operations)
    if old and old != target:
        raise ValueError("当前实例已绑定另一份独立操作日志，不能静默更换")
    if initialize:
        with journal(target, initialize=True):
            pass
    elif not target.is_file():
        raise ValueError("Independent dispatch journal is missing")
    folder = operations / CONTROL
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = folder / ("journal-" + uuid4().hex + ".tmp")
    tmp.write_text(str(target))
    tmp.replace(folder / "journal-location")
    return target


@contextmanager
def journal(path, *, initialize=False):
    path = Path(path).resolve()
    mode = "rwc" if initialize else "rw"
    connection = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=10)
    with closing(connection) as db:
        os.chmod(path, 0o600)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        if initialize:
            db.execute("""CREATE TABLE IF NOT EXISTS intents(
                seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, request TEXT NOT NULL,
                descriptor TEXT NOT NULL, recorded TEXT NOT NULL, UNIQUE(kind,request))""")
            db.execute("""CREATE TABLE IF NOT EXISTS journal_owner(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), writer TEXT NOT NULL,
                sealed INTEGER NOT NULL CHECK(sealed IN (0,1)))""")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def journal_prefix_sha256(db, sequence):
    """Hash the exact append-only request records present at a confirmed cut."""
    digest = sha256()
    for row in db.execute(
        "SELECT seq,kind,request,descriptor,recorded FROM intents WHERE seq<=? ORDER BY seq",
        (sequence,),
    ):
        digest.update(json.dumps(tuple(row), ensure_ascii=True, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def journal_watermark(db, minimum, *, cut=None):
    if type(minimum) is not int or minimum < 0:
        raise ValueError("Invalid external intent watermark")
    lower, upper, count = db.execute("""SELECT
        COALESCE((SELECT MIN(seq) FROM intents),1),
        COALESCE((SELECT MAX(seq) FROM intents),0),
        (SELECT COUNT(*) FROM intents)""").fetchone()
    if upper < minimum:
        raise ValueError("Independent dispatch journal watermark has regressed")
    if lower != 1 or count != upper:
        raise ValueError("Independent dispatch journal has a missing sequence")
    if cut is not None and "externalIntentSha256" in cut:
        bound = cut["externalIntentSeq"]
        if type(bound) is not int or not 0 <= bound <= upper:
            raise ValueError("Invalid confirmed intent watermark")
        if journal_prefix_sha256(db, bound) != cut["externalIntentSha256"]:
            raise ValueError("Independent dispatch journal does not match the confirmed cut")
    return upper


def legacy_publication_journal_contains(operations, platform, operation_id):
    """Check independent admission when local publication records are unavailable."""
    from .recovery import load_chain

    try:
        path = journal_path(operations)
        if path is None or not path.is_file():
            raise ValueError("Independent dispatch journal is missing")
        cut, _ = load_chain(path.parent)
        if cut is None:
            raise ValueError("Recovery cut is missing")
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=10)) as db:
            db.execute("BEGIN")
            journal_watermark(db, cut["externalIntentSeq"], cut=cut)
            rows = db.execute(
                "SELECT descriptor FROM intents WHERE kind='legacy' AND request=?",
                (operation_id,),
            ).fetchall()
            if not rows:
                return False
            if len(rows) != 1:
                raise ValueError("Duplicate independent publication request")
            descriptor = json.loads(rows[0][0])
            if (
                not isinstance(descriptor, dict)
                or descriptor.get("requestId") != operation_id
                or descriptor.get("operationId") != operation_id
                or not isinstance(descriptor.get("platform"), str)
                or not descriptor["platform"].strip()
            ):
                raise ValueError("Invalid legacy publication descriptor")
            return descriptor["platform"] == platform
    except (OSError, ValueError, KeyError, AttributeError, TypeError, sqlite3.Error):
        raise HTTPException(503, "独立原发布请求日志不可用，暂时无法核对发布状态") from None


def check_released_records(release, records, journal_seq):
    if not isinstance(release, dict):
        raise ValueError("Invalid reconciliation release record")
    watermark = release.get("watermark")
    cutoff = release.get("externalIntentSeq")
    count = release.get("reconciled")
    if (
        type(watermark) is not int or watermark < 1
        or type(cutoff) is not int or cutoff < 0
        or type(count) is not int or count < 0
        or cutoff + count > journal_seq
        or not isinstance(records, dict)
        or len(records) != count
        or any(str(seq) not in records for seq in range(cutoff + 1, cutoff + count + 1))
    ):
        raise ValueError("Reconciliation evidence does not cover the released journal prefix")


def validate_cancel_evidence(kind, request, descriptor, entry):
    if kind != "scheduled_cancel":
        return
    operation = descriptor.get("operationId")
    receipt = entry.get("receipt")
    if entry.get("outcome") == "not_sent" and receipt is None:
        return
    if (
        entry.get("outcome") != "confirmed"
        or not operation
        or not valid_cancel_receipt(operation, request, receipt)
    ):
        raise ValueError(
            "Cancellation evidence must match the original request and its acknowledgement"
        )


def validate_recovery_result(row, entry):
    """Check reconciliation evidence against its original dispatch intent."""
    if (
        row is None
        or not isinstance(entry, dict)
        or entry.get("request") != row["request"]
        or entry.get("outcome") not in ("confirmed", "not_sent")
        or not isinstance(entry.get("evidence"), str)
        or not entry["evidence"].strip()
    ):
        raise ValueError("Each result must match an original request and cite evidence")
    descriptor = row["descriptor"]
    if not isinstance(descriptor, dict):
        raise ValueError("Invalid dispatch intent descriptor")
    validate_cancel_evidence(row["kind"], row["request"], descriptor, entry)
    receipt = entry.get("receipt")
    if receipt is None:
        return
    identity = {
        name: descriptor[name]
        for name in (
            "operationId", "accountId", "workId", "versionId", "reviewId",
            "platform", "subject", "generation", "attemptId", "sessionId", "mode",
        )
        if name in descriptor
    }
    identity["requestId"] = row["request"]
    if row["kind"] == "scheduled" and "action" in descriptor:
        identity["action"] = descriptor["action"]
    if row["kind"] in ("scheduled", "scheduled_cancel") and "generation" in descriptor:
        identity["bindingGeneration"] = descriptor["generation"]
    if row["kind"] == "scheduled_cancel":
        identity["cancelRequestId"] = row["request"]
    if not isinstance(receipt, dict) or any(
        field in receipt and (type(receipt[field]) is not type(value) or receipt[field] != value)
        for field, value in identity.items()
    ):
        raise ValueError("The external receipt belongs to another original request")
    action = descriptor.get("action")
    if row["kind"] == "scheduled" and isinstance(action, str) and action in CHANNEL_EFFECTS and "effect" in receipt:
        effect = receipt["effect"]
        if (not isinstance(effect, str)
                or (entry["outcome"] == "confirmed" and effect != CHANNEL_EFFECTS[action])
                or (entry["outcome"] == "not_sent" and effect in COMMITTED_STATES)):
            raise ValueError("The external receipt effect conflicts with the original request")


def validate_released_evidence(db, control, journal_seq, *, require_release=False):
    """Keep outgoing work and backup watermarks behind the same evidence check."""
    evidence = control / "reconciliation.json"
    release = control / "release.json"
    if require_release and not release.is_file():
        raise ValueError("Reconciliation evidence requires the original release record")
    records = json.loads(evidence.read_text(encoding="utf-8")) if evidence.is_file() else {}
    if release.is_file():
        check_released_records(json.loads(release.read_text(encoding="utf-8")), records, journal_seq)
    validate_reconciliation_entries(db, records)
    return records


def validate_reconciliation_entries(db, records):
    if not isinstance(records, dict):
        raise ValueError("Invalid reconciliation evidence")
    for seq, entry in records.items():
        row = db.execute(
            "SELECT kind,request,descriptor FROM intents WHERE seq=?", (seq,)
        ).fetchone()
        intent = {**dict(row), "descriptor": json.loads(row["descriptor"])} if row is not None else None
        validate_recovery_result(intent, entry)


def archived_reconciliation(archive, manifest, db):
    """Return verified prior-cut proof, separate from the current release window."""
    digest = manifest.get("reconciliationSha256")
    if digest is None:
        return {}
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Invalid archived reconciliation digest")
    raw = archive_entry(archive, f"objects/{digest}").read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Archived reconciliation bytes do not match their digest")
    records = json.loads(raw)
    cutoff = manifest["externalIntentSeq"]
    if not isinstance(records, dict) or any(
        not seq.isascii() or not seq.isdecimal() or str(int(seq)) != seq or not 1 <= int(seq) <= cutoff
        for seq in records
    ):
        raise ValueError("Archived reconciliation falls outside its recovery watermark")
    validate_reconciliation_entries(db, records)
    return records


def prior_reconciliation(archive, control, db):
    hold = control / "hold.json"
    release = control / "release.json"
    marker = hold if hold.is_file() else release
    if not marker.is_file():
        return {}
    active = json.loads(marker.read_text(encoding="utf-8"))
    if not isinstance(active, dict) or type(watermark := active.get("watermark")) is not int or watermark < 1:
        raise ValueError("Invalid recovery control watermark")
    path = archive_entry(archive, f"cuts/{watermark:08d}.json")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest["sequence"] != watermark or manifest["externalIntentSeq"] != active.get("externalIntentSeq"):
        raise ValueError("Recovery control does not match its archived watermark")
    return archived_reconciliation(archive, manifest, db)


def before_dispatch(operations, kind, request_id, descriptor):
    """This durable, independently kept reservation precedes the potentially external submit."""
    require_dispatch(operations)
    control = Path(operations) / CONTROL
    try:
        path = journal_path(operations)
    except (OSError, ValueError):
        raise HTTPException(503, "独立原请求日志不可用，本次未发出") from None
    if path is None:
        if journal_control_present(control):
            raise HTTPException(503, "独立原请求日志不可用，本次未发出")
        return
    if not path.is_file():
        raise HTTPException(503, "独立原请求日志不可用，本次未发出")
    safe = {
        k: descriptor.get(k)
        for k in (
            "accountId",
            "platform",
            "workId",
            "versionId",
            "reviewId",
            "generation",
            "subject",
            "operationId",
            "feeCents",
            "mode",
            "sessionId",
            "afterSeq",
            "attemptId",
            "action",
        )
        if k in descriptor
    }
    safe["requestId"] = str(request_id)
    try:
        with journal(path) as db:
            manifest = latest_archive_cut(path.parent)
            journal_seq = journal_watermark(db, manifest["externalIntentSeq"] if manifest is not None else 0, cut=manifest)
            owner = db.execute(
                "SELECT writer,sealed FROM journal_owner WHERE singleton=1"
            ).fetchone()
            writer = read_writer_identity(control)
            if owner is None or owner["writer"] != writer or owner["sealed"]:
                raise HTTPException(423, "独立操作日志写权限已封存或转移，本次未发出")
            validate_released_evidence(
                db, control, journal_seq, require_release=needs_release_record(control, manifest, writer)
            )
            prior_reconciliation(path.parent, control, db)
            if db.execute(
                "SELECT 1 FROM intents WHERE kind=? AND request=?",
                (kind, str(request_id)),
            ).fetchone():
                raise HTTPException(409, "独立日志已有原请求，须核查原操作；不再发出")
            db.execute(
                "INSERT INTO intents(kind,request,descriptor,recorded) VALUES(?,?,?,?)",
                (
                    kind,
                    str(request_id),
                    json.dumps(safe, sort_keys=True, ensure_ascii=False),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        raise HTTPException(503, "独立原请求日志不可写，本次未发出") from None


def restored_artifact_path(operations, attempt, original):
    """Map only an artifact inside its original attempt, leaving digest verification to the caller."""
    operations = Path(operations).resolve()
    origin = operations / CONTROL / "restore-origin.json"
    if not origin.is_file():
        return original
    try:
        sources = json.loads(origin.read_text())["sourceOperations"]
        for source in sources:
            old_folder = Path(source) / "work-run-effects" / attempt
            if original.is_relative_to(old_folder):
                relative = original.relative_to(old_folder)
                return (operations / "work-run-effects" / attempt / relative).resolve()
    except (OSError, ValueError, KeyError):
        pass
    return original
