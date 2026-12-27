-- Shared write authority for the original scheduled live draft. Apply as the dedicated schema owner.
BEGIN;

CREATE SCHEMA dispatch_handoff;

CREATE TABLE dispatch_handoff.ledger_metadata (
    singleton boolean PRIMARY KEY CHECK (singleton),
    identity uuid NOT NULL
);

INSERT INTO dispatch_handoff.ledger_metadata (singleton, identity)
VALUES (true, pg_catalog.gen_random_uuid());

CREATE TABLE dispatch_handoff.operation (
    operation_id text PRIMARY KEY CHECK (operation_id ~ '^[0-9a-f]{32}$'),
    request_id text NOT NULL UNIQUE CHECK (request_id ~ '^[0-9a-f]{64}$'),
    descriptor jsonb NOT NULL,
    files_sha256 text NOT NULL CHECK (files_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK ((descriptor ->> 'requestId' = request_id) IS TRUE),
    CHECK ((descriptor @> '{"platform":"wechat-oa","action":"draft","mode":"live"}') IS TRUE),
    CHECK ((jsonb_typeof(descriptor -> 'files') = 'array') IS TRUE),
    CHECK ((descriptor ->> 'draftContentSha256' ~ '^[0-9a-f]{64}$') IS TRUE),
    CHECK ((
        descriptor ->> 'dueAt' ~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
        AND descriptor ->> 'expiresAt' ~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
        AND CASE WHEN pg_input_is_valid(descriptor ->> 'dueAt', 'timestamptz')
                  AND pg_input_is_valid(descriptor ->> 'expiresAt', 'timestamptz')
            THEN (descriptor ->> 'dueAt')::timestamptz <= (descriptor ->> 'expiresAt')::timestamptz
            ELSE false
        END
    ) IS TRUE),
    CHECK ((descriptor ->> 'generation' ~ '^[1-9][0-9]*$') IS TRUE),
    CHECK ((jsonb_typeof(descriptor -> 'generation') = 'number') IS TRUE),
    CHECK ((length(btrim(descriptor ->> 'accountId')) > 0
        AND length(btrim(descriptor ->> 'subject')) > 0
        AND length(btrim(descriptor ->> 'workId')) > 0
        AND length(btrim(descriptor ->> 'versionId')) > 0
        AND length(btrim(descriptor ->> 'reviewId')) > 0) IS TRUE)
);

CREATE TABLE dispatch_handoff.delivery (
    operation_id text PRIMARY KEY REFERENCES dispatch_handoff.operation,
    generation bigint NOT NULL DEFAULT 0,
    owner text,
    expires_at timestamptz,
    send_generation bigint,
    suppression jsonb,
    acknowledgement jsonb,
    result jsonb,
    settled_at timestamptz,
    fee_quote_cents integer,
    CONSTRAINT delivery_fee_quote_check CHECK (
        fee_quote_cents IS NULL OR (send_generation IS NOT NULL AND fee_quote_cents BETWEEN 0 AND 1000000000)
    ),
    CHECK ((generation = 0 AND owner IS NULL AND expires_at IS NULL)
        OR (generation > 0 AND owner IS NOT NULL AND expires_at IS NOT NULL)),
    CHECK (send_generation IS NULL OR send_generation BETWEEN 1 AND generation),
    CHECK (suppression IS NULL OR (send_generation IS NULL AND jsonb_typeof(suppression) = 'object')),
    CHECK (acknowledgement IS NULL OR send_generation IS NOT NULL),
    CHECK ((result IS NULL AND settled_at IS NULL)
        OR (result IS NOT NULL AND settled_at IS NOT NULL AND send_generation IS NOT NULL))
);

CREATE TABLE dispatch_handoff.subject_barrier (
    platform text NOT NULL,
    subject text NOT NULL,
    operation_id text NOT NULL UNIQUE REFERENCES dispatch_handoff.delivery,
    PRIMARY KEY (platform, subject)
);

CREATE FUNCTION dispatch_handoff.register(
    original_operation text, original_request text, original_descriptor jsonb, files_digest text
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO dispatch_handoff.operation (operation_id, request_id, descriptor, files_sha256)
    VALUES (original_operation, original_request, original_descriptor, files_digest)
    ON CONFLICT (operation_id) DO NOTHING;
    IF NOT FOUND THEN
        PERFORM 1 FROM dispatch_handoff.operation
        WHERE operation_id = original_operation AND request_id = original_request
          AND descriptor = original_descriptor AND files_sha256 = files_digest;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'operation is already registered with different content' USING ERRCODE = '23505';
        END IF;
    END IF;

    INSERT INTO dispatch_handoff.delivery (operation_id) VALUES (original_operation)
    ON CONFLICT DO NOTHING;
END
$$;

CREATE FUNCTION dispatch_handoff.suppress(original_operation text, stop jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    original_request text;
    original_descriptor jsonb;
    stored_stop jsonb;
    marked_generation bigint;
    date_pattern constant text :=
        '^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ]([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]+)?(Z|[+-][0-9]{2}:[0-5][0-9])$';
BEGIN
    SELECT o.request_id, o.descriptor, d.suppression, d.send_generation
    INTO original_request, original_descriptor, stored_stop, marked_generation
    FROM dispatch_handoff.delivery d JOIN dispatch_handoff.operation o USING (operation_id)
    WHERE d.operation_id = original_operation FOR UPDATE OF d;
    IF NOT FOUND OR marked_generation IS NOT NULL OR stop IS NULL THEN
        RETURN false;
    END IF;
    IF stored_stop IS NOT NULL THEN
        RETURN stored_stop = stop;
    END IF;

    IF jsonb_typeof(original_descriptor -> 'accountId') <> 'string' OR stop <> jsonb_build_object(
        'schedule', left(original_request, 32), 'request', original_request,
        'operation', original_operation, 'account', original_descriptor -> 'accountId',
        'platform', original_descriptor -> 'platform', 'state', stop -> 'state',
        'replacement', stop -> 'replacement', 'replacementIntent', stop -> 'replacementIntent',
        'dueAt', stop -> 'dueAt', 'onTimeUntil', stop -> 'onTimeUntil', 'expiresAt', stop -> 'expiresAt'
    ) THEN
        RETURN false;
    END IF;

    IF stop ->> 'state' = 'withdrawn' THEN
        IF NOT stop @> '{"replacement":null,"replacementIntent":null,"dueAt":null,"onTimeUntil":null,"expiresAt":null}' THEN
            RETURN false;
        END IF;
    ELSIF stop ->> 'state' = 'superseded' THEN
        IF (jsonb_typeof(stop -> 'replacement') = 'string'
            AND stop ->> 'replacement' ~ '^[0-9a-f]{32}$'
            AND stop ->> 'replacement' <> stop ->> 'schedule'
            AND jsonb_typeof(stop -> 'replacementIntent') = 'string'
            AND stop ->> 'replacementIntent' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
            AND stop ->> 'dueAt' ~ date_pattern
            AND stop ->> 'onTimeUntil' ~ date_pattern
            AND stop ->> 'expiresAt' ~ date_pattern
            AND pg_input_is_valid(stop ->> 'dueAt', 'timestamptz')
            AND pg_input_is_valid(stop ->> 'onTimeUntil', 'timestamptz')
            AND pg_input_is_valid(stop ->> 'expiresAt', 'timestamptz')) IS NOT TRUE THEN
            RETURN false;
        END IF;
        IF (stop ->> 'dueAt')::timestamptz > (stop ->> 'onTimeUntil')::timestamptz
           OR (stop ->> 'onTimeUntil')::timestamptz > (stop ->> 'expiresAt')::timestamptz THEN
            RETURN false;
        END IF;
    ELSE
        RETURN false;
    END IF;

    UPDATE dispatch_handoff.delivery d SET suppression = stop
    WHERE d.operation_id = original_operation;
    RETURN true;
END
$$;

CREATE FUNCTION dispatch_handoff.claim(
    original_operation text, claimant text, lease_seconds integer
) RETURNS TABLE (generation bigint, permission text, request_id text, descriptor jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF claimant IS NULL OR btrim(claimant) = '' OR lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 3600 THEN
        RAISE EXCEPTION 'invalid dispatch lease' USING ERRCODE = '22023';
    END IF;
    PERFORM 1 FROM dispatch_handoff.delivery d WHERE d.operation_id = original_operation FOR UPDATE;
    RETURN QUERY
    UPDATE dispatch_handoff.delivery d
    SET generation = d.generation + 1, owner = claimant,
        expires_at = clock_timestamp() + make_interval(secs => lease_seconds)
    FROM dispatch_handoff.operation o
    WHERE d.operation_id = original_operation AND o.operation_id = d.operation_id AND d.result IS NULL
      AND d.suppression IS NULL
      AND (d.expires_at IS NULL OR d.expires_at <= clock_timestamp())
      AND (d.send_generation IS NOT NULL OR (
          clock_timestamp() BETWEEN (o.descriptor ->> 'dueAt')::timestamptz
                                AND (o.descriptor ->> 'expiresAt')::timestamptz
          AND NOT EXISTS (
              SELECT 1 FROM dispatch_handoff.subject_barrier b
              WHERE b.platform = o.descriptor ->> 'platform' AND b.subject = o.descriptor ->> 'subject'
          )
      ))
    RETURNING d.generation, CASE WHEN d.send_generation IS NULL THEN 'send' ELSE 'read' END,
        o.request_id, o.descriptor;
END
$$;

CREATE FUNCTION dispatch_handoff.mark_before_send(
    original_operation text, claimant text, claim_generation bigint
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM 1 FROM dispatch_handoff.delivery d WHERE d.operation_id = original_operation FOR UPDATE;
    INSERT INTO dispatch_handoff.subject_barrier (platform, subject, operation_id)
    SELECT o.descriptor ->> 'platform', o.descriptor ->> 'subject', o.operation_id
    FROM dispatch_handoff.operation o JOIN dispatch_handoff.delivery d USING (operation_id)
    WHERE d.operation_id = original_operation AND d.owner = claimant AND d.generation = claim_generation
      AND d.expires_at > clock_timestamp() AND d.send_generation IS NULL AND d.suppression IS NULL
      AND clock_timestamp() BETWEEN (o.descriptor ->> 'dueAt')::timestamptz
                                AND (o.descriptor ->> 'expiresAt')::timestamptz
    ON CONFLICT (platform, subject) DO NOTHING;
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    -- Inserting the subject barrier may have waited for a concurrent transaction.
    UPDATE dispatch_handoff.delivery d SET send_generation = claim_generation
    FROM dispatch_handoff.operation o
    WHERE d.operation_id = original_operation AND o.operation_id = d.operation_id
      AND d.expires_at > clock_timestamp() AND clock_timestamp() <= (o.descriptor ->> 'expiresAt')::timestamptz;
    IF NOT FOUND THEN
        DELETE FROM dispatch_handoff.subject_barrier b WHERE b.operation_id = original_operation;
        RETURN false;
    END IF;
    RETURN true;
END
$$;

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

CREATE FUNCTION dispatch_handoff.acknowledge(
    original_operation text, claimant text, claim_generation bigint, acknowledgement jsonb
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    stored_acknowledgement jsonb;
BEGIN
    SELECT d.acknowledgement INTO stored_acknowledgement
    FROM dispatch_handoff.delivery d WHERE d.operation_id = original_operation FOR UPDATE;

    PERFORM 1
    FROM dispatch_handoff.delivery d JOIN dispatch_handoff.operation o USING (operation_id)
    WHERE d.operation_id = original_operation AND d.owner = claimant AND d.generation = claim_generation
      AND d.send_generation = claim_generation AND d.expires_at > clock_timestamp() AND d.result IS NULL
      AND EXISTS (SELECT 1 FROM dispatch_handoff.subject_barrier b WHERE b.operation_id = original_operation)
      AND acknowledge.acknowledgement = jsonb_build_object(
          'requestId', o.request_id,
          'channelReceiptId', acknowledge.acknowledgement -> 'channelReceiptId',
          'observedAt', acknowledge.acknowledgement -> 'observedAt'
      )
      AND jsonb_typeof(acknowledge.acknowledgement -> 'channelReceiptId') = 'string'
      AND length(acknowledge.acknowledgement ->> 'channelReceiptId') BETWEEN 1 AND 512
      AND acknowledge.acknowledgement ->> 'channelReceiptId' ~ '^[A-Za-z0-9_-]+$'
      AND acknowledge.acknowledgement ->> 'observedAt' ~
          '^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ]([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]+)?(Z|[+-][0-9]{2}:[0-5][0-9])$'
      AND pg_input_is_valid(acknowledge.acknowledgement ->> 'observedAt', 'timestamptz');
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    IF stored_acknowledgement IS NOT NULL THEN
        RETURN stored_acknowledgement = acknowledge.acknowledgement;
    END IF;

    UPDATE dispatch_handoff.delivery d SET acknowledgement = acknowledge.acknowledgement
    WHERE d.operation_id = original_operation AND d.expires_at > clock_timestamp();
    RETURN FOUND;
END
$$;

CREATE FUNCTION dispatch_handoff.settle(
    original_operation text, claimant text, claim_generation bigint, receipt jsonb
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM 1 FROM dispatch_handoff.delivery d WHERE d.operation_id = original_operation FOR UPDATE;
    UPDATE dispatch_handoff.delivery d
    SET result = receipt, settled_at = clock_timestamp()
    FROM dispatch_handoff.operation o
    WHERE d.operation_id = original_operation AND o.operation_id = d.operation_id
      AND d.owner = claimant AND d.generation = claim_generation AND d.expires_at > clock_timestamp()
      AND d.send_generation IS NOT NULL AND d.result IS NULL
      AND EXISTS (SELECT 1 FROM dispatch_handoff.subject_barrier b WHERE b.operation_id = original_operation)
      AND (d.acknowledgement IS NULL OR (
          receipt -> 'channelReceiptId' = d.acknowledgement -> 'channelReceiptId'
          AND receipt -> 'draftAcknowledgedAt' = d.acknowledgement -> 'observedAt'
      ))
      AND receipt @> jsonb_build_object(
          'operationId', o.operation_id, 'requestId', o.request_id,
          'accountId', o.descriptor -> 'accountId', 'versionId', o.descriptor -> 'versionId',
          'bindingGeneration', o.descriptor -> 'generation', 'subject', o.descriptor -> 'subject',
          'workId', o.descriptor -> 'workId', 'reviewId', o.descriptor -> 'reviewId',
          'platform', 'wechat-oa', 'mode', 'live', 'effect', 'draft', 'filesSha256', o.files_sha256,
          'readbackVerified', true,
          'draftReadback', jsonb_build_object(
              'mediaId', receipt -> 'channelReceiptId', 'subject', o.descriptor -> 'subject',
              'bindingGeneration', o.descriptor -> 'generation',
              'contentSha256', o.descriptor -> 'draftContentSha256', 'observedAt', receipt -> 'observedAt'
          )
      )
      AND jsonb_typeof(receipt -> 'channelReceiptId') = 'string'
      AND length(receipt ->> 'channelReceiptId') BETWEEN 1 AND 512
      AND receipt ->> 'channelReceiptId' ~ '^[A-Za-z0-9_-]+$'
      AND receipt ->> 'observedAt' ~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
      AND receipt ->> 'draftAcknowledgedAt' ~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
      AND CASE WHEN pg_input_is_valid(receipt ->> 'observedAt', 'timestamptz')
                AND pg_input_is_valid(receipt ->> 'draftAcknowledgedAt', 'timestamptz')
          THEN (receipt ->> 'observedAt')::timestamptz >= (receipt ->> 'draftAcknowledgedAt')::timestamptz
          ELSE false
      END;
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    DELETE FROM dispatch_handoff.subject_barrier b WHERE b.operation_id = original_operation;
    RETURN true;
END
$$;

CREATE FUNCTION dispatch_handoff.runtime_version()
RETURNS integer LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp
RETURN 3;

CREATE FUNCTION dispatch_handoff.ledger_identity()
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
RETURN (SELECT identity FROM dispatch_handoff.ledger_metadata WHERE singleton);

REVOKE ALL ON SCHEMA dispatch_handoff FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA dispatch_handoff FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA dispatch_handoff FROM PUBLIC;

COMMIT;
