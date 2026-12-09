-- Migracion v4: Lock atomico por etiqueta en sync_jobs y error_code en checkpoints (Fase 7.2)

CREATE UNIQUE INDEX IF NOT EXISTS uq_sync_jobs_active_label
    ON sync_jobs (label_id)
    WHERE status IN ('QUEUED', 'RUNNING');

ALTER TABLE sync_checkpoints ADD COLUMN last_error_code TEXT;
