-- Capture this checkpoint as the schema owner while all ledger writers are stopped.
-- Run with psql -XqAt -v ON_ERROR_STOP=1 -f dispatch_handoff_checkpoint.sql.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL TimeZone = 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';

DO $$
BEGIN
    IF dispatch_handoff.runtime_version() IS DISTINCT FROM 3 OR dispatch_handoff.ledger_identity() IS NULL THEN
        RAISE EXCEPTION 'Expected a version 3 shared draft ledger with an identity';
    END IF;
END
$$;

WITH records (relation, operation_id, row_hash) AS (
    SELECT 'operation', o.operation_id, encode(sha256(convert_to(to_jsonb(o)::text, 'UTF8')), 'hex')
        FROM dispatch_handoff.operation o
    UNION ALL
    SELECT 'delivery', d.operation_id, encode(sha256(convert_to(to_jsonb(d)::text, 'UTF8')), 'hex')
        FROM dispatch_handoff.delivery d
    UNION ALL
    SELECT 'subject_barrier', b.operation_id, encode(sha256(convert_to(to_jsonb(b)::text, 'UTF8')), 'hex')
        FROM dispatch_handoff.subject_barrier b
), checks AS (
    SELECT t.relation, count(r.row_hash) AS row_count,
           encode(sha256(convert_to(coalesce(string_agg(r.row_hash, '' ORDER BY r.operation_id COLLATE "C"), ''),
                                    'UTF8')), 'hex') AS content_hash
    FROM (VALUES ('operation'), ('delivery'), ('subject_barrier')) AS t(relation)
    LEFT JOIN records r USING (relation)
    GROUP BY t.relation
)
SELECT jsonb_build_object(
    'format', 1,
    'runtimeVersion', dispatch_handoff.runtime_version(),
    'ledgerId', dispatch_handoff.ledger_identity(),
    'tables', jsonb_object_agg(relation, jsonb_build_object('rows', row_count, 'sha256', content_hash))
)
FROM checks;

COMMIT;
