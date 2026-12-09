"""Repositorios SQLite de FinTrack (Fase 5.2)."""

from storage.repositories.account_repo import (
    AccountRepository,
    BankAssociationConflictError,
    GmailAccountRecord,
    LabelMappingRecord,
)
from storage.repositories.email_repo import (
    EmailBatchSaveReport,
    EmailCandidateFilterResult,
    EmailRepository,
    EmailStorageEntry,
    STATUS_BANK_CONFLICT,
)
from storage.repositories.own_account_repo import (
    BankProfileRecord,
    OwnAccountLookupIndex,
    OwnAccountRecord,
    OwnAccountRepository,
    OwnCardRecord,
)
from storage.repositories.sync_checkpoint_repo import (
    SyncCheckpointRecord,
    SyncCheckpointRepository,
)
from storage.repositories.sync_job_repo import (
    ActiveLabelJobConflictError,
    SyncJobRecord,
    SyncJobRepository,
)
from storage.repositories.sync_run_repo import SyncRunRepository
from storage.repositories.transaction_repo import (
    TransactionRepository,
    TransactionSaveReport,
)

__all__ = [
    "AccountRepository",
    "BankAssociationConflictError",
    "BankProfileRecord",
    "EmailBatchSaveReport",
    "EmailCandidateFilterResult",
    "EmailRepository",
    "EmailStorageEntry",
    "GmailAccountRecord",
    "LabelMappingRecord",
    "OwnAccountLookupIndex",
    "OwnAccountRecord",
    "OwnAccountRepository",
    "OwnCardRecord",
    "STATUS_BANK_CONFLICT",
    "SyncCheckpointRecord",
    "SyncCheckpointRepository",
    "ActiveLabelJobConflictError",
    "SyncJobRecord",
    "SyncJobRepository",
    "SyncRunRepository",
    "TransactionRepository",
    "TransactionSaveReport",
]
