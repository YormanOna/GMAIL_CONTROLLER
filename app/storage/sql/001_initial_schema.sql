-- Migracion inicial de FinTrack (Fase 5.1)
-- Principio permanente: Desarrollar para un banco, disenar para multiples bancos.

CREATE TABLE IF NOT EXISTS gmail_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_address TEXT NOT NULL UNIQUE,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_profiles (
    bank_code TEXT PRIMARY KEY,
    own_accounts_complete INTEGER NOT NULL DEFAULT 0 CHECK (own_accounts_complete IN (0, 1)),
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS label_bank_mappings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES gmail_accounts(id) ON DELETE RESTRICT,
    label_id TEXT NOT NULL,
    label_name TEXT NOT NULL,
    bank_code TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE (account_id, label_id)
);

CREATE INDEX IF NOT EXISTS idx_mappings_bank
    ON label_bank_mappings (bank_code);

CREATE TABLE IF NOT EXISTS own_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bank_code TEXT NOT NULL,
    account_type TEXT NOT NULL CHECK (account_type IN ('CHECKING', 'SAVINGS', 'CREDIT_LINE', 'OTHER')),
    account_number_masked TEXT NOT NULL,
    last4 TEXT NOT NULL CHECK (length(last4) = 4),
    alias TEXT,
    currency TEXT NOT NULL DEFAULT 'USD',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_own_accounts_lookup
    ON own_accounts (bank_code, is_active, last4);

CREATE TABLE IF NOT EXISTS own_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bank_code TEXT NOT NULL,
    card_type TEXT NOT NULL CHECK (card_type IN ('DEBIT_CARD', 'CREDIT_CARD')),
    card_number_masked TEXT NOT NULL,
    last4 TEXT NOT NULL CHECK (length(last4) = 4),
    alias TEXT,
    linked_own_account_id INTEGER REFERENCES own_accounts(id) ON DELETE SET NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_own_cards_lookup
    ON own_cards (bank_code, is_active, last4);

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES gmail_accounts(id) ON DELETE RESTRICT,
    label_mapping_id INTEGER REFERENCES label_bank_mappings(id) ON DELETE SET NULL,
    source TEXT NOT NULL CHECK (source IN ('gmail', 'local_raw', 'json_import')),
    status TEXT NOT NULL CHECK (status IN ('EMPTY', 'SUCCESS', 'PARTIAL', 'FAILED')),
    total_received INTEGER NOT NULL DEFAULT 0,
    within_limit INTEGER NOT NULL DEFAULT 0,
    unique_processed INTEGER NOT NULL DEFAULT 0,
    duplicate_occurrences INTEGER NOT NULL DEFAULT 0,
    valid_transactions INTEGER NOT NULL DEFAULT 0,
    skipped_non_transactional INTEGER NOT NULL DEFAULT 0,
    skipped_not_ready INTEGER NOT NULL DEFAULT 0,
    skipped_incompatible INTEGER NOT NULL DEFAULT 0,
    unsupported_type INTEGER NOT NULL DEFAULT 0,
    parse_errors INTEGER NOT NULL DEFAULT 0,
    processing_errors INTEGER NOT NULL DEFAULT 0,
    parser_version TEXT NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_account_started
    ON sync_runs (account_id, started_at_utc DESC);

CREATE TABLE IF NOT EXISTS emails (
    account_id INTEGER NOT NULL REFERENCES gmail_accounts(id) ON DELETE RESTRICT,
    email_id TEXT NOT NULL,
    thread_id TEXT,
    sender TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    date_header TEXT NOT NULL DEFAULT '',
    email_date_iso TEXT,
    internal_date_ms INTEGER,
    root_mime_type TEXT NOT NULL DEFAULT 'unknown',
    selected_mime_type TEXT NOT NULL DEFAULT 'unknown',
    snippet TEXT NOT NULL DEFAULT '',
    content_sha256 TEXT NOT NULL DEFAULT '',
    first_seen_run_id TEXT REFERENCES sync_runs(run_id) ON DELETE SET NULL,
    last_seen_run_id TEXT REFERENCES sync_runs(run_id) ON DELETE SET NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (account_id, email_id)
);

CREATE INDEX IF NOT EXISTS idx_emails_account_date
    ON emails (account_id, email_date_iso DESC, email_id DESC);

CREATE INDEX IF NOT EXISTS idx_emails_thread
    ON emails (account_id, thread_id);

CREATE TABLE IF NOT EXISTS email_bodies (
    account_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    sanitized_plain TEXT,
    sanitized_html TEXT,
    sanitized_clean_content TEXT,
    sanitization_applied INTEGER NOT NULL DEFAULT 1 CHECK (sanitization_applied IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (account_id, email_id),
    FOREIGN KEY (account_id, email_id)
        REFERENCES emails(account_id, email_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS email_label_mappings (
    account_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    label_mapping_id INTEGER NOT NULL REFERENCES label_bank_mappings(id) ON DELETE RESTRICT,
    label_id TEXT NOT NULL,
    bank_code TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    notification_type TEXT NOT NULL,
    is_transactional INTEGER NOT NULL CHECK (is_transactional IN (0, 1)),
    cleaning_status TEXT NOT NULL,
    parse_status TEXT NOT NULL,
    parse_errors_json TEXT NOT NULL DEFAULT '[]',
    parser_version TEXT NOT NULL,
    run_id TEXT REFERENCES sync_runs(run_id) ON DELETE SET NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (account_id, email_id, label_mapping_id),
    FOREIGN KEY (account_id, email_id)
        REFERENCES emails(account_id, email_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_elm_account_label_status
    ON email_label_mappings (account_id, label_id, parse_status);

CREATE TABLE IF NOT EXISTS bank_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    item_index INTEGER NOT NULL DEFAULT 0 CHECK (item_index >= 0),
    label_mapping_id INTEGER REFERENCES label_bank_mappings(id) ON DELETE SET NULL,
    run_id TEXT REFERENCES sync_runs(run_id) ON DELETE SET NULL,
    bank_code TEXT NOT NULL,
    bank_name TEXT NOT NULL,
    notification_type TEXT NOT NULL,
    transaction_type TEXT NOT NULL,
    direction TEXT NOT NULL,
    amount_str TEXT NOT NULL,
    currency TEXT NOT NULL,
    currency_source TEXT NOT NULL CHECK (currency_source IN ('EXTRACTED', 'BANK_CONFIG')),
    source_account_masked TEXT,
    destination_account_masked TEXT,
    destination_bank TEXT,
    card_number_masked TEXT,
    merchant TEXT,
    atm_location TEXT,
    service_provider TEXT,
    service_reference TEXT,
    base_amount_str TEXT,
    fee_amount_str TEXT,
    beneficiary TEXT,
    description TEXT,
    reference TEXT,
    transaction_date TEXT,
    transaction_time TEXT,
    email_date_iso TEXT,
    source_own_account_id INTEGER REFERENCES own_accounts(id) ON DELETE SET NULL,
    destination_own_account_id INTEGER REFERENCES own_accounts(id) ON DELETE SET NULL,
    own_card_id INTEGER REFERENCES own_cards(id) ON DELETE SET NULL,
    account_relationship TEXT NOT NULL DEFAULT 'UNKNOWN'
        CHECK (account_relationship IN ('INTERNAL_OWN', 'EXTERNAL_OUTFLOW', 'EXTERNAL_INFLOW', 'UNKNOWN')),
    is_internal_transfer INTEGER NOT NULL DEFAULT 0 CHECK (is_internal_transfer IN (0, 1)),
    parser_version TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    FOREIGN KEY (account_id, email_id)
        REFERENCES emails(account_id, email_id)
        ON DELETE RESTRICT,
    UNIQUE (account_id, email_id, item_index)
);

CREATE INDEX IF NOT EXISTS idx_tx_account_date_id
    ON bank_transactions (account_id, transaction_date DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_tx_account_rel_date
    ON bank_transactions (account_id, account_relationship, transaction_date DESC);

CREATE INDEX IF NOT EXISTS idx_tx_account_bank_type
    ON bank_transactions (account_id, bank_code, transaction_type);
