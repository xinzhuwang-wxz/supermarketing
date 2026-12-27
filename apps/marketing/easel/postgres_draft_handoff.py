"""PostgreSQL authority for the original scheduled WeChat draft."""

from contextlib import closing, contextmanager, suppress
from hashlib import sha256
import json
import os
import stat
from uuid import UUID, uuid4

from .effect_recovery import canonical


class HandoffPending(RuntimeError):
    """The shared authority did not confirm the requested operation."""

    def __init__(self):
        super().__init__("共享草稿写权或回执尚未确认，请核查原操作。")


def draft_handoff_from_environment() -> "PostgresDraftHandoff | None":
    """Select shared authority explicitly. A bad configuration retains the shared write fence."""
    path = os.environ.get("SUPERMARKETING_DRAFT_HANDOFF_DSN_FILE")
    configured_identity = os.environ.get("SUPERMARKETING_DRAFT_HANDOFF_LEDGER_ID")
    if path is None and configured_identity is None:
        return None
    try:
        identity = str(UUID(configured_identity or ""))
    except ValueError:
        identity = None

    def connect():
        if not path or identity is None:
            raise HandoffPending()
        from psycopg import connect as postgres_connect

        fd = os.open(os.path.expanduser(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) not in (0o400, 0o600):
                raise HandoffPending()
            data = stream.read(4097)
        if not 1 <= len(data) <= 4096 or not (dsn := data.decode("utf-8").strip()):
            raise HandoffPending()
        return postgres_connect(dsn, connect_timeout=3, options="-c statement_timeout=5000 -c lock_timeout=4000")

    return PostgresDraftHandoff(connect, require_runtime_role=True, expected_identity=identity)


class PostgresDraftHandoff:
    def __init__(self, connect, *, lease_seconds=300, require_runtime_role=False, expected_identity=None):
        """Accept a factory for fresh PostgreSQL DB-API connections in transaction mode."""
        self._connect = connect
        self._owner = uuid4().hex
        self._lease_seconds = lease_seconds
        self._require_runtime_role = require_runtime_role
        self._expected_identity = expected_identity

    def check_ready(self):
        """Confirm the restricted runtime role and schema are usable without mutating state."""
        with self._transaction():
            pass

    def _check_runtime_role(self, cursor):
        cursor.execute("""
            SELECT dispatch_handoff.runtime_version(), NOT pg_has_role(current_user, nspowner, 'MEMBER'),
                   dispatch_handoff.ledger_identity()::text
            FROM pg_catalog.pg_namespace WHERE nspname = 'dispatch_handoff'
        """)
        if self._expected_identity is None or cursor.fetchone() != (3, True, self._expected_identity):
            raise HandoffPending()
        cursor.execute("""
            SELECT NOT EXISTS (
                SELECT FROM (VALUES ('dispatch_handoff.operation'), ('dispatch_handoff.delivery'),
                                    ('dispatch_handoff.subject_barrier'), ('dispatch_handoff.ledger_metadata')) AS t(relation)
                WHERE has_table_privilege(current_user, relation, 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
                   OR has_any_column_privilege(current_user, relation, 'INSERT,UPDATE')
            )
        """)
        if cursor.fetchone() != (True,):
            raise HandoffPending()
        cursor.execute("""
            SELECT o.operation_id, o.request_id, o.descriptor, d.operation_id,
                   d.send_generation, d.suppression, d.acknowledgement, d.result, d.fee_quote_cents
            FROM dispatch_handoff.operation o JOIN dispatch_handoff.delivery d USING (operation_id)
            LIMIT 0
        """)
        cursor.execute("""
            SELECT bool_and(has_function_privilege(current_user, routine, 'EXECUTE'))
              AND NOT has_function_privilege(current_user, 'dispatch_handoff.mark_before_send(text,text,bigint)', 'EXECUTE')
            FROM (VALUES ('dispatch_handoff.register(text,text,jsonb,text)'),
                         ('dispatch_handoff.suppress(text,jsonb)'),
                         ('dispatch_handoff.claim(text,text,integer)'),
                         ('dispatch_handoff.mark_before_send(text,text,bigint,integer)'),
                         ('dispatch_handoff.acknowledge(text,text,bigint,jsonb)'),
                         ('dispatch_handoff.settle(text,text,bigint,jsonb)')) AS f(routine)
        """)
        if cursor.fetchone() != (True,):
            raise HandoffPending()

    @contextmanager
    def _transaction(self):
        try:
            with closing(self._connect()) as connection:
                try:
                    if getattr(connection, "autocommit", False):
                        raise HandoffPending()
                    with closing(connection.cursor()) as cursor:
                        if self._require_runtime_role:
                            self._check_runtime_role(cursor)
                        yield cursor
                    connection.commit()
                except BaseException:
                    with suppress(Exception):
                        connection.rollback()
                    raise
        except Exception:
            # Driver diagnostics can contain connection settings or bound data.
            pass
        else:
            return
        raise HandoffPending() from None

    def reserve(self, descriptor: dict, fee_cents: int) -> int:
        """Return the committed send lease generation for the supplied operation."""
        if type(fee_cents) is not int or not 0 <= fee_cents <= 10**9:
            raise HandoffPending()
        with self._transaction() as cursor:
            operation = descriptor["operationId"]
            self._register(cursor, descriptor)
            generation = self._claim(cursor, operation, "send")
            cursor.execute(
                "SELECT dispatch_handoff.mark_before_send(%s, %s, %s, %s::integer)",
                (operation, self._owner, generation, fee_cents),
            )
            self._require_confirmation(cursor)
        return generation

    @staticmethod
    def _register(cursor, descriptor):
        cursor.execute(
            "SELECT dispatch_handoff.register(%s, %s, %s::jsonb, %s)",
            (descriptor["operationId"], descriptor["requestId"], json.dumps(descriptor),
             sha256(canonical(descriptor["files"]).encode()).hexdigest()),
        )

    def suppress(self, descriptor: dict, stop: dict) -> bool:
        """Commit a stop for the original draft before it can acquire send authority."""
        with self._transaction() as cursor:
            self._register(cursor, descriptor)
            cursor.execute(
                "SELECT dispatch_handoff.suppress(%s, %s::jsonb)",
                (descriptor["operationId"], json.dumps(stop)),
            )
            row = cursor.fetchone()
            if not row or type(row[0]) is not bool:
                raise HandoffPending()
        return row[0]

    def suppression(self, descriptor: dict) -> dict | None:
        """Read the exact original operation's committed calendar stop."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT o.request_id = %s AND o.descriptor = %s::jsonb, d.suppression "
                "FROM dispatch_handoff.operation o JOIN dispatch_handoff.delivery d USING (operation_id) "
                "WHERE o.operation_id = %s",
                (descriptor["requestId"], json.dumps(descriptor), descriptor["operationId"]),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            matching, stop = row
            if matching is not True:
                raise HandoffPending()
            if isinstance(stop, (str, bytes, bytearray)):
                stop = json.loads(stop)
            if stop is not None and not isinstance(stop, dict):
                raise HandoffPending()
        return stop

    def claim_read(self, descriptor: dict) -> int:
        """Return a committed read lease for an already registered operation."""
        with self._transaction() as cursor:
            operation = descriptor["operationId"]
            cursor.execute(
                "SELECT 1 FROM dispatch_handoff.operation "
                "WHERE operation_id = %s AND request_id = %s AND descriptor = %s::jsonb",
                (operation, descriptor["requestId"], json.dumps(descriptor)),
            )
            if cursor.fetchone() is None:
                raise HandoffPending()
            generation = self._claim(cursor, operation, "read")
        return generation

    def admitted(self, descriptor: dict) -> bool:
        """Check for a committed send marker for this exact original operation."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT o.request_id = %s AND o.descriptor = %s::jsonb, d.send_generation IS NOT NULL "
                "FROM dispatch_handoff.operation o JOIN dispatch_handoff.delivery d USING (operation_id) "
                "WHERE o.operation_id = %s",
                (descriptor["requestId"], json.dumps(descriptor), descriptor["operationId"]),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            matching, admitted = row
            if matching is not True or type(admitted) is not bool:
                raise HandoffPending()
        return admitted

    def fee_quote(self, descriptor: dict) -> int | None:
        """Return the recorded fee quote for this admitted operation, if known."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT d.fee_quote_cents FROM dispatch_handoff.operation o "
                "JOIN dispatch_handoff.delivery d USING (operation_id) "
                "WHERE o.operation_id = %s AND o.request_id = %s AND o.descriptor = %s::jsonb "
                "AND d.send_generation IS NOT NULL",
                (descriptor["operationId"], descriptor["requestId"], json.dumps(descriptor)),
            )
            row = cursor.fetchone()
            if row is None:
                raise HandoffPending()
            fee = row[0]
            if fee is not None and (type(fee) is not int or not 0 <= fee <= descriptor["maxFeeCents"]):
                raise HandoffPending()
        return fee

    def acknowledge(self, descriptor: dict, acknowledgement: dict, generation: int) -> None:
        """Commit the original provider draft identifier before any readback."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT dispatch_handoff.acknowledge(%s, %s, %s, %s::jsonb)",
                (descriptor["operationId"], self._owner, generation, json.dumps(acknowledgement)),
            )
            self._require_confirmation(cursor)

    def acknowledgement(self, descriptor: dict) -> dict | None:
        """Read the committed acknowledgement for the exact original descriptor."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT d.acknowledgement FROM dispatch_handoff.delivery d "
                "JOIN dispatch_handoff.operation o USING (operation_id) "
                "WHERE o.operation_id = %s AND o.request_id = %s AND o.descriptor = %s::jsonb",
                (descriptor["operationId"], descriptor["requestId"], json.dumps(descriptor)),
            )
            row = cursor.fetchone()
            if row is None or row[0] is None:
                return None
            evidence = row[0]
            if isinstance(evidence, (str, bytes, bytearray)):
                evidence = json.loads(evidence)
            if not isinstance(evidence, dict) or evidence.get("requestId") != descriptor["requestId"]:
                raise HandoffPending()
        return evidence

    def settle(self, descriptor: dict, receipt: dict, generation: int) -> None:
        """Commit an independently verified receipt against the original lease."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT dispatch_handoff.settle(%s, %s, %s, %s::jsonb)",
                (descriptor["operationId"], self._owner, generation, json.dumps(receipt)),
            )
            self._require_confirmation(cursor)

    def result(self, operation: str) -> dict | None:
        """Read a committed receipt scoped to the original operation."""
        with self._transaction() as cursor:
            cursor.execute(
                "SELECT result FROM dispatch_handoff.delivery WHERE operation_id = %s",
                (operation,),
            )
            row = cursor.fetchone()
            if row is None or row[0] is None:
                return None
            receipt = row[0]
            if isinstance(receipt, (str, bytes, bytearray)):
                receipt = json.loads(receipt)
            if not isinstance(receipt, dict) or receipt.get("operationId") != operation:
                raise HandoffPending()
        return receipt

    @staticmethod
    def _require_confirmation(cursor):
        row = cursor.fetchone()
        if row is None or row[0] is not True:
            raise HandoffPending()

    def _claim(self, cursor, operation, expected_permission):
        cursor.execute(
            "SELECT generation, permission FROM dispatch_handoff.claim(%s, %s, %s)",
            (operation, self._owner, self._lease_seconds),
        )
        row = cursor.fetchone()
        if row is None:
            raise HandoffPending()
        generation, permission = row
        if type(generation) is not int or generation < 1 or permission != expected_permission:
            raise HandoffPending()
        return generation
