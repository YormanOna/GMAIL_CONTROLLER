-- Migracion v3: Persistencia de jobs de sincronizacion para API local (Fase 7.1)
-- Principio permanente: Desarrollar para un banco, disenar para multiples bancos.

CREATE TABLE IF NOT EXISTS sync_jobs (
    job_id TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES gmail_accounts(id) ON DELETE RESTRICT,
    label_mapping_id INTEGER NOT NULL REFERENCES label_bank_mappings(id) ON DELETE CASCADE,
    label_id TEXT NOT NULL,
    bank_code TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('incremental', 'auto', 'backfill')),
    batch_size INTEGER NOT NULL DEFAULT 50 CHECK (batch_size BETWEEN 1 AND 100),
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'CANCELLED', 'FAILED')),
    stage TEXT NOT NULL DEFAULT 'QUEUED',
    batch_number INTEGER NOT NULL DEFAULT 0,
    discovered_ids INTEGER NOT NULL DEFAULT 0,
    skipped_already_processed INTEGER NOT NULL DEFAULT 0,
    skipped_conflicts INTEGER NOT NULL DEFAULT 0,
    fetched_and_processed INTEGER NOT NULL DEFAULT 0,
    new_transactions INTEGER NOT NULL DEFAULT 0,
    non_transactional INTEGER NOT NULL DEFAULT 0,
    errors_count INTEGER NOT NULL DEFAULT 0,
    backfill_completed INTEGER NOT NULL DEFAULT 0 CHECK (backfill_completed IN (0, 1)),
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    error_code TEXT,
    error_message TEXT,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sync_jobs_label_status
    ON sync_jobs (label_id, status);

CREATE INDEX IF NOT EXISTS idx_sync_jobs_account_started
    ON sync_jobs (account_id, started_at_utc DESC);
