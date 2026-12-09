"""Esquemas Pydantic v2 de la API FinTrack (Fase 7.1).

Garantia financiera: todos los campos monetarios usan estrictamente `str` (nunca `float`).
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ErrorBodyOut(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelopeOut(BaseModel):
    error: ErrorBodyOut


class HealthResponse(BaseModel):
    status: str
    parser_version: str
    db_ready: bool
    interrupted_jobs_recovered: int = 0


class AuthStatusResponse(BaseModel):
    has_credentials_file: bool
    has_saved_token: bool
    connected: bool
    needs_reauth: bool
    account_email: str | None = None
    auth_source: str
    oauth_flow_state: str = "IDLE"
    detail: str


class AuthStartResponse(BaseModel):
    mode: str
    authorization_url: str | None = None
    state: str | None = None
    detail: str


class AuthConnectResponse(BaseModel):
    connected: bool
    account_email: str | None = None
    auth_source: str
    detail: str


class GmailLabelOut(BaseModel):
    id: str
    name: str
    type: str
    messages_total: int
    messages_unread: int
    threads_total: int
    mapped_bank_code: str | None = None
    label_mapping_id: int | None = None
    backfill_completed: bool | None = None
    last_synced_at_utc: str | None = None


class GmailLabelsResponse(BaseModel):
    account_email: str
    cached: bool
    labels: list[GmailLabelOut]


class BankInfoOut(BaseModel):
    code: str
    name: str
    country: str
    default_currency: str
    supported_notification_types: list[str]


class BanksListResponse(BaseModel):
    banks: list[BankInfoOut]


class LabelMappingCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label_id: str = Field(min_length=1, max_length=256)
    label_name: str = Field(min_length=1, max_length=256)
    bank_code: str = Field(min_length=1, max_length=64)
    account_email: str | None = Field(default=None, max_length=256)
    allow_bank_reassignment: bool = False


class CheckpointSummaryOut(BaseModel):
    last_history_id: str | None = None
    backfill_completed: bool = False
    last_sync_mode: str | None = None
    last_sync_status: str | None = None
    consecutive_failures: int = 0
    next_retry_at_utc: str | None = None
    last_synced_at_utc: str | None = None
    last_error_summary: str | None = None


class LabelMappingOut(BaseModel):
    id: int
    account_id: int
    label_id: str
    label_name: str
    bank_code: str
    is_active: bool
    created_at_utc: str
    updated_at_utc: str
    checkpoint: CheckpointSummaryOut | None = None


class MappingsListResponse(BaseModel):
    account_email: str
    mappings: list[LabelMappingOut]


class TransactionItemOut(BaseModel):
    id: int
    account_id: int
    email_id: str
    item_index: int
    bank_code: str
    bank_name: str
    notification_type: str
    transaction_type: str
    direction: str
    amount: str
    currency: str
    currency_source: str
    source_account_masked: str | None = None
    destination_account_masked: str | None = None
    destination_bank: str | None = None
    card_number_masked: str | None = None
    merchant: str | None = None
    atm_location: str | None = None
    service_provider: str | None = None
    service_reference: str | None = None
    base_amount: str | None = None
    fee_amount: str | None = None
    beneficiary: str | None = None
    description: str | None = None
    reference: str | None = None
    transaction_date: str | None = None
    transaction_time: str | None = None
    email_date_iso: str | None = None
    source_own_account_id: int | None = None
    destination_own_account_id: int | None = None
    own_card_id: int | None = None
    account_relationship: str
    is_internal_transfer: bool


class TransactionsPageResponse(BaseModel):
    account_email: str
    items: list[TransactionItemOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class TransactionDetailOut(TransactionItemOut):
    email_subject: str | None = None
    email_sender: str | None = None
    email_snippet: str | None = None
    mapping_label_id: str | None = None
    mapping_label_name: str | None = None
    email_parse_status: str | None = None
    parser_version: str
    sanitized_clean_content: str | None = None


class SummaryResponse(BaseModel):
    account_email: str
    total_transactions: int
    totals_by_currency_direction: dict[str, dict[str, str]]
    totals_excluding_internal: dict[str, dict[str, str]]
    totals_by_relationship: dict[str, dict[str, dict[str, str]]]
    counts_by_transaction_type: dict[str, int]
    email_status_counts: dict[str, int]


class SkippedEmailOut(BaseModel):
    email_id: str
    label_id: str
    label_name: str | None = None
    bank_code: str
    validation_status: str
    notification_type: str
    is_transactional: bool
    cleaning_status: str
    parse_status: str
    parse_errors: list[str]
    parser_version: str
    sender: str
    subject: str
    email_date_iso: str | None = None
    snippet: str


class SkippedEmailsResponse(BaseModel):
    account_email: str
    items: list[SkippedEmailOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class OwnAccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bank_code: str = Field(min_length=1, max_length=64)
    account_type: str = Field(pattern="^(CHECKING|SAVINGS|CREDIT_LINE|OTHER)$")
    account_number_masked: str = Field(min_length=4, max_length=64)
    alias: str | None = Field(default=None, max_length=120)
    currency: str = Field(default="USD", min_length=3, max_length=8)


class OwnAccountOut(BaseModel):
    id: int
    bank_code: str
    account_type: str
    account_number_masked: str
    last4: str
    alias: str | None = None
    currency: str
    is_active: bool
    created_at_utc: str
    updated_at_utc: str


class OwnCardCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bank_code: str = Field(min_length=1, max_length=64)
    card_type: str = Field(pattern="^(DEBIT_CARD|CREDIT_CARD)$")
    card_number_masked: str = Field(min_length=4, max_length=64)
    alias: str | None = Field(default=None, max_length=120)
    linked_own_account_id: int | None = None


class OwnCardOut(BaseModel):
    id: int
    bank_code: str
    card_type: str
    card_number_masked: str
    last4: str
    alias: str | None = None
    linked_own_account_id: int | None = None
    is_active: bool
    created_at_utc: str
    updated_at_utc: str


class BankCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    complete: bool


class BankProfileOut(BaseModel):
    bank_code: str
    own_accounts_complete: bool
    updated_at_utc: str


class ReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_email: str | None = None
    bank_code: str | None = None


class ReconciliationReportOut(BaseModel):
    total_evaluated: int
    internal_own: int
    external_outflow: int
    external_inflow: int
    unknown: int
    ambiguous_matches: int
    updated_rows: int


class SyncJobCreateRequest(BaseModel):
    """Solicitud para encolar un job de sincronizacion (batch_size fijo en 50 en servidor)."""

    model_config = ConfigDict(extra="forbid")

    label_id: str = Field(min_length=1, max_length=256)
    label_name: str | None = Field(default=None, min_length=1, max_length=256)
    bank_code: str = Field(min_length=1, max_length=64)
    account_email: str | None = Field(default=None, max_length=256)
    mode: Literal["incremental", "backfill", "auto"] = "auto"
    max_batches: int = Field(default=1, ge=1, le=10)
    allow_bank_reassignment: bool = False


class SyncJobOut(BaseModel):
    job_id: str
    account_id: int
    label_mapping_id: int
    label_id: str
    bank_code: str
    mode: str
    batch_size: int
    status: str
    stage: str
    batch_number: int
    discovered_ids: int
    skipped_already_processed: int
    skipped_conflicts: int
    fetched_and_processed: int
    new_transactions: int
    non_transactional: int
    errors_count: int
    backfill_completed: bool
    cancel_requested: bool
    error_code: str | None = None
    error_message: str | None = None
    started_at_utc: str
    finished_at_utc: str | None = None
    updated_at_utc: str


class SyncJobsPageResponse(BaseModel):
    account_email: str
    items: list[SyncJobOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class SyncJobCancelResponse(BaseModel):
    job_id: str
    cancel_requested: bool
    status: str


class SkippedLabelInCheckOut(BaseModel):
    label_id: str
    label_name: str
    reason: str
    retry_after: int | None = None


class SyncCheckLabelReportOut(BaseModel):
    label_id: str
    label_name: str
    bank_code: str
    status: str
    discovered_ids: int
    skipped_already_processed: int
    skipped_conflicts: int
    fetched_and_processed: int
    new_transactions: int
    non_transactional: int
    errors_count: int
    error_code: str | None = None


class SyncCheckNewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_email: str | None = Field(default=None, max_length=256)
    label_id: str | None = Field(default=None, max_length=256)


class SyncCheckNewResponse(BaseModel):
    checked_at_utc: str
    in_progress: bool = False
    has_updates: bool
    new_transactions: int
    skipped: int
    skipped_labels: list[SkippedLabelInCheckOut]
    label_reports: list[SyncCheckLabelReportOut]
