-- Apply as the schema owner with psql -v runtime_role=<dedicated login role>.
BEGIN;

GRANT USAGE ON SCHEMA dispatch_handoff TO :"runtime_role";
GRANT SELECT (operation_id, request_id, descriptor)
    ON dispatch_handoff.operation TO :"runtime_role";
GRANT SELECT (operation_id, send_generation, suppression, acknowledgement, result, fee_quote_cents)
    ON dispatch_handoff.delivery TO :"runtime_role";
GRANT EXECUTE ON FUNCTION
    dispatch_handoff.runtime_version(),
    dispatch_handoff.ledger_identity(),
    dispatch_handoff.register(text, text, jsonb, text),
    dispatch_handoff.suppress(text, jsonb),
    dispatch_handoff.claim(text, text, integer),
    dispatch_handoff.mark_before_send(text, text, bigint, integer),
    dispatch_handoff.acknowledge(text, text, bigint, jsonb),
    dispatch_handoff.settle(text, text, bigint, jsonb)
TO :"runtime_role";

COMMIT;
