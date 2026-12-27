-- Stop all workers and Web instances using this ledger before applying the migration.
-- Apply as the dedicated schema owner with psql -v ON_ERROR_STOP=1.
-- Reapply dispatch_handoff_runtime_grants.sql for each runtime role before starting upgraded peers.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;

-- Abort rather than waiting if a peer transaction still holds a ledger table lock.
LOCK TABLE dispatch_handoff.operation, dispatch_handoff.delivery, dispatch_handoff.subject_barrier
    IN ACCESS EXCLUSIVE MODE NOWAIT;

DO $$
BEGIN
    IF dispatch_handoff.runtime_version() IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'dispatch_handoff migration requires runtime version 1';
    END IF;
END
$$;

CREATE TABLE dispatch_handoff.ledger_metadata (
    singleton boolean PRIMARY KEY CHECK (singleton),
    identity uuid NOT NULL
);

INSERT INTO dispatch_handoff.ledger_metadata (singleton, identity)
VALUES (true, pg_catalog.gen_random_uuid());

CREATE FUNCTION dispatch_handoff.ledger_identity()
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
RETURN (SELECT identity FROM dispatch_handoff.ledger_metadata WHERE singleton);

REVOKE ALL ON dispatch_handoff.ledger_metadata FROM PUBLIC;
REVOKE ALL ON FUNCTION dispatch_handoff.ledger_identity() FROM PUBLIC;

CREATE OR REPLACE FUNCTION dispatch_handoff.runtime_version()
RETURNS integer LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp
RETURN 2;

COMMIT;
