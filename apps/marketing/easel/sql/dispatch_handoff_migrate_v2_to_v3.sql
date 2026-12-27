-- Stop all workers and Web instances using this ledger before applying the migration.
-- Apply as the dedicated schema owner with psql -v ON_ERROR_STOP=1.
-- Reapply dispatch_handoff_runtime_grants.sql for each runtime role before starting upgraded peers.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;

LOCK TABLE dispatch_handoff.operation, dispatch_handoff.delivery, dispatch_handoff.subject_barrier
    IN ACCESS EXCLUSIVE MODE NOWAIT;

DO $$
BEGIN
    IF dispatch_handoff.runtime_version() IS DISTINCT FROM 2 THEN
        RAISE EXCEPTION 'dispatch_handoff migration requires runtime version 2';
    END IF;
END
$$;

ALTER TABLE dispatch_handoff.delivery
    ADD COLUMN fee_quote_cents integer,
    ADD CONSTRAINT delivery_fee_quote_check CHECK (
        fee_quote_cents IS NULL OR (send_generation IS NOT NULL AND fee_quote_cents BETWEEN 0 AND 1000000000)
    );

CREATE FUNCTION dispatch_handoff.mark_before_send(
    original_operation text, claimant text, claim_generation bigint, fee_quote integer
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF fee_quote IS NULL OR fee_quote NOT BETWEEN 0 AND 1000000000 THEN
        RETURN false;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM dispatch_handoff.operation o
        WHERE o.operation_id = original_operation
          AND CASE WHEN jsonb_typeof(o.descriptor -> 'maxFeeCents') = 'number'
                   AND o.descriptor ->> 'maxFeeCents' ~ '^(0|[1-9][0-9]{0,9})$'
              THEN (o.descriptor ->> 'maxFeeCents')::bigint BETWEEN fee_quote AND 1000000000
              ELSE false
          END
    ) THEN
        RETURN false;
    END IF;

    IF NOT dispatch_handoff.mark_before_send(original_operation, claimant, claim_generation) THEN
        RETURN false;
    END IF;

    UPDATE dispatch_handoff.delivery d SET fee_quote_cents = fee_quote
    WHERE d.operation_id = original_operation;
    RETURN true;
END
$$;

REVOKE ALL ON FUNCTION dispatch_handoff.mark_before_send(text, text, bigint, integer) FROM PUBLIC;

-- Revoke direct grants, including any granted to a group role. Dependent grants
-- made by those roles are revoked with their grant options.
REVOKE ALL ON FUNCTION dispatch_handoff.mark_before_send(text, text, bigint) FROM PUBLIC CASCADE;
DO $$
DECLARE
    runtime_role name;
BEGIN
    FOR runtime_role IN
        SELECT DISTINCT role.rolname
        FROM pg_proc AS fn
        CROSS JOIN LATERAL aclexplode(fn.proacl) AS acl
        JOIN pg_roles AS role ON role.oid = acl.grantee
        WHERE fn.oid = 'dispatch_handoff.mark_before_send(text,text,bigint)'::regprocedure
          AND acl.grantee <> fn.proowner
    LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION dispatch_handoff.mark_before_send(text, text, bigint) FROM %I CASCADE',
                       runtime_role);
    END LOOP;
END
$$;

CREATE OR REPLACE FUNCTION dispatch_handoff.runtime_version()
RETURNS integer LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp
RETURN 3;

COMMIT;
