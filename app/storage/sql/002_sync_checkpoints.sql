-- Migracion v2: Checkpoints de sincronizacion automatica y modo en sync_runs (Fase 6.1)
-- Principio permanente: Desarrollar para un banco, disenar para multiples bancos.

CREATE TABLE IF NOT EXISTS sync_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES gmail_accounts(id) ON DELETE RESTRICT,
    label_mapping_id INTEGER NOT NULL REFERENCES label_bank_mappings(id) ON DELETE CASCADE,
    label_id TEXT NOT NULL,
    last_history_id TEXT,
    newest_internal_date_ms INTEGER,
    backfill_page_token TEXT,
    backfill_before_epoch_sec INTEGER,
    backfill_completed INTEGER NOT NULL DEFAULT 0 CHECK (backfill_completed IN (0, 1)),
    last_sync_mode TEXT CHECK (last_sync_mode IS NULL OR last_sync_mode IN ('INCREMENTAL', 'BACKFILL', 'REPROCESS')),
    last_sync_status TEXT CHECK (last_sync_status IS NULL OR last_sync_status IN ('OK', 'PARTIAL', 'ERROR', 'SKIPPED')),
    last_sync_run_id TEXT REFERENCES sync_runs(run_id) ON DELETE SET NULL,
    last_error_summary TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    next_retry_at_utc TEXT,
    last_synced_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE (account_id, label_mapping_id)
);

CREATE INDEX IF NOT EXISTS idx_sync_cp_account_retry
    ON sync_checkpoints (account_id, backfill_completed, next_retry_at_utc);

ALTER TABLE sync_runs ADD COLUMN sync_mode TEXT NOT NULL DEFAULT 'manual';
