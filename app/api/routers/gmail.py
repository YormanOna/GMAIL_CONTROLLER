"""Endpoint de etiquetas Gmail con cache TTL corto."""

from fastapi import APIRouter, Depends, Query

from api.dependencies import APIContainer, get_container
from api.schemas import GmailLabelOut, GmailLabelsResponse
from storage.repositories.account_repo import AccountRepository
from storage.repositories.sync_checkpoint_repo import SyncCheckpointRepository

router = APIRouter(prefix="/api/gmail", tags=["gmail"])


@router.get("/labels", response_model=GmailLabelsResponse)
def list_gmail_labels(
    refresh: bool = Query(default=False),
    container: APIContainer = Depends(get_container),
) -> GmailLabelsResponse:
    """Devuelve etiquetas personalizadas de Gmail (cacheado) cruzadas con mappings locales."""
    gmail = container.new_gmail_client()
    gmail.connect_from_saved_token()
    profile = gmail.get_profile()
    account_email = str(profile.get("emailAddress") or "").strip().lower()

    cached_items = None if refresh else container.get_cached_labels(account_email)
    was_cached = cached_items is not None
    if cached_items is None:
        cached_items = gmail.get_labels(include_system=False, include_details=True)
        container.set_cached_labels(account_email, cached_items)

    acc_repo = AccountRepository(container.db)
    acc = acc_repo.get_or_create_gmail_account(account_email)
    mappings_by_label = {
        m.label_id: m for m in acc_repo.list_label_mappings(acc.id, active_only=True)
    }
    cp_by_mapping = {
        cp.label_mapping_id: cp
        for cp in SyncCheckpointRepository(container.db).list_checkpoints_by_account(acc.id)
    }

    labels_out: list[GmailLabelOut] = []
    for raw in cached_items:
        lid = str(raw["id"])
        mapping = mappings_by_label.get(lid)
        cp = cp_by_mapping.get(mapping.id) if mapping is not None else None
        labels_out.append(
            GmailLabelOut(
                id=lid,
                name=str(raw.get("name") or lid),
                type=str(raw.get("type") or "user"),
                messages_total=int(raw.get("messages_total", 0) or 0),
                messages_unread=int(raw.get("messages_unread", 0) or 0),
                threads_total=int(raw.get("threads_total", 0) or 0),
                mapped_bank_code=mapping.bank_code if mapping is not None else None,
                label_mapping_id=mapping.id if mapping is not None else None,
                backfill_completed=cp.backfill_completed if cp is not None else None,
                last_synced_at_utc=cp.last_synced_at_utc if cp is not None else None,
            )
        )

    return GmailLabelsResponse(
        account_email=acc.email_address,
        cached=was_cached,
        labels=labels_out,
    )
