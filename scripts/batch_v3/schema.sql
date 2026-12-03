-- V3 owns only this schema. Runtime state is never stored in Git commits.
CREATE SCHEMA IF NOT EXISTS batch_v3;

CREATE TABLE IF NOT EXISTS batch_v3.schema_versions (
    version integer PRIMARY KEY,
    checksum text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS batch_v3.trials (
    namespace text PRIMARY KEY CHECK (namespace ~ '^trial-[a-z0-9][a-z0-9-]{0,73}$'),
    start_at timestamptz NOT NULL,
    end_at timestamptz NOT NULL CHECK (end_at > start_at),
    config jsonb NOT NULL,
    config_hash text NOT NULL CHECK (config_hash ~ '^[0-9a-f]{64}$'),
    code_revision text NOT NULL,
    paused boolean NOT NULL DEFAULT false,
    stop_requested boolean NOT NULL DEFAULT false,
    control_reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    control_updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    plan_sealed_at timestamptz,
    expected_job_ids jsonb,
    plan_hash text,
    expected_job_count integer CHECK (expected_job_count >= 0)
);

CREATE TABLE IF NOT EXISTS batch_v3.jobs (
    job_id text PRIMARY KEY CHECK (job_id ~ '^[0-9a-f]{64}$'),
    namespace text NOT NULL REFERENCES batch_v3.trials(namespace),
    batch text NOT NULL,
    scope text NOT NULL,
    due_at timestamptz NOT NULL,
    deadline_at timestamptz NOT NULL CHECK (deadline_at > due_at),
    not_before timestamptz NOT NULL,
    payload jsonb NOT NULL,
    intent_hash text NOT NULL CHECK (intent_hash ~ '^[0-9a-f]{64}$'),
    state text NOT NULL CHECK (state IN (
        'queued', 'running', 'retry_wait', 'collected_verified',
        'published_verified', 'failed', 'source_unavailable',
        'deadline_missed', 'publication_unknown', 'paused_by_policy', 'stopped'
    )),
    phase text NOT NULL DEFAULT 'requested',
    generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 3),
    retry_seconds integer NOT NULL CHECK (retry_seconds BETWEEN 900 AND 86400),
    owner text,
    lease_until timestamptz,
    active_attempt_id uuid,
    fence_token bigint,
    checkpoints jsonb NOT NULL DEFAULT '{}'::jsonb,
    result jsonb,
    last_error jsonb,
    deadline_met boolean,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    UNIQUE (namespace, batch, scope, due_at),
    CHECK ((state = 'running') = (owner IS NOT NULL AND lease_until IS NOT NULL AND active_attempt_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS jobs_ready ON batch_v3.jobs(namespace, not_before, due_at, job_id)
    WHERE state IN ('queued', 'retry_wait');
CREATE INDEX IF NOT EXISTS jobs_expiring ON batch_v3.jobs(namespace, lease_until)
    WHERE state = 'running';

CREATE TABLE IF NOT EXISTS batch_v3.attempts (
    attempt_id uuid PRIMARY KEY,
    fence_token bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id text NOT NULL REFERENCES batch_v3.jobs(job_id),
    generation bigint NOT NULL,
    owner text NOT NULL,
    code_revision text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    outcome text,
    detail jsonb,
    UNIQUE (job_id, generation)
);

CREATE INDEX IF NOT EXISTS attempts_started ON batch_v3.attempts(started_at, job_id)
    WHERE generation > 1;

CREATE TABLE IF NOT EXISTS batch_v3.events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    namespace text NOT NULL REFERENCES batch_v3.trials(namespace),
    job_id text REFERENCES batch_v3.jobs(job_id),
    attempt_id uuid REFERENCES batch_v3.attempts(attempt_id),
    generation bigint,
    kind text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS events_by_job ON batch_v3.events(namespace, job_id, event_id);

CREATE OR REPLACE FUNCTION batch_v3.reject_event_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'batch_v3 events are append-only';
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'batch_v3_events_append_only'
                   AND tgrelid = 'batch_v3.events'::regclass) THEN
        CREATE TRIGGER batch_v3_events_append_only BEFORE UPDATE OR DELETE
        ON batch_v3.events FOR EACH ROW EXECUTE FUNCTION batch_v3.reject_event_mutation();
    END IF;
END $$;
