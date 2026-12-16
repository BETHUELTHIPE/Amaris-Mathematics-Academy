BEGIN;

CREATE SCHEMA IF NOT EXISTS amaris_celery;

CREATE TABLE IF NOT EXISTS amaris_celery.task_run (
    task_id varchar(255) PRIMARY KEY,
    task_name varchar(255) NOT NULL,
    state varchar(12) NOT NULL CHECK (
        state IN ('QUEUED', 'STARTED', 'RETRY', 'SUCCESS', 'FAILURE', 'REVOKED', 'REJECTED', 'IGNORED')
    ),
    attempt integer NOT NULL CHECK (attempt >= 0),
    state_order smallint NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
);

CREATE INDEX IF NOT EXISTS task_run_recent
    ON amaris_celery.task_run (updated_at DESC, task_id DESC);
CREATE INDEX IF NOT EXISTS task_run_name_recent
    ON amaris_celery.task_run (task_name, updated_at DESC, task_id DESC);
CREATE INDEX IF NOT EXISTS task_run_state_recent
    ON amaris_celery.task_run (state, updated_at DESC, task_id DESC);

COMMIT;
