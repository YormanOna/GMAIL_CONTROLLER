"""Endpoints de bancos dinamicos (`BankRegistry`) y asociaciones etiqueta-banco."""

from fastapi import APIRouter, Depends, Query

from api.dependencies import APIContainer, get_container, resolve_account, verify_local_token
from api.errors import APIError
from api.schemas import (
    BankInfoOut,
    BanksListResponse,
    CheckpointSummaryOut,
    LabelMappingCreateRequest,
    LabelMappingOut,
    MappingsListResponse,
)
from models.bank import BankLabelMapping
from storage.repositories.account_repo import AccountRepository
from storage.repositories.sync_checkpoint_repo import SyncCheckpointRepository

router = APIRouter(prefix="/api", tags=["banks"])


@router.get("/banks", response_model=BanksListResponse)
def list_registered_banks(container: APIContainer = Depends(get_container)) -> BanksListResponse:
    """Lista dinamicamente los bancos disponibles desde BankRegistry."""
    modules = container.registry.list_banks()
    return BanksListResponse(
        banks=[
            BankInfoOut(
                code=mod.config.code,
                name=mod.config.name,
                country=mod.config.country,
                default_currency=mod.config.default_currency,
                supported_notification_types=sorted(
                    set(mod.transaction_parsers.keys())
                    | set(mod.specific_cleaners.keys())
                    | set(mod.non_transactional_types)
                ),
            )
            for mod in modules
        ]
    )


def _to_mapping_out(m, cp) -> LabelMappingOut:
    cp_out = None
    if cp is not None:
        cp_out = CheckpointSummaryOut(
            last_history_id=cp.last_history_id,
            backfill_completed=cp.backfill_completed,
            last_sync_mode=cp.last_sync_mode,
            last_sync_status=cp.last_sync_status,
            consecutive_failures=cp.consecutive_failures,
            next_retry_at_utc=cp.next_retry_at_utc,
            last_synced_at_utc=cp.last_synced_at_utc,
            last_error_summary=cp.last_error_summary,
        )
    return LabelMappingOut(
        id=m.id,
        account_id=m.account_id,
        label_id=m.label_id,
        label_name=m.label_name,
        bank_code=m.bank_code,
        is_active=m.is_active,
        created_at_utc=m.created_at_utc,
        updated_at_utc=m.updated_at_utc,
        checkpoint=cp_out,
    )


@router.get("/mappings", response_model=MappingsListResponse)
def list_mappings(
    account_email: str | None = Query(default=None),
    active_only: bool = Query(default=True),
    container: APIContainer = Depends(get_container),
) -> MappingsListResponse:
    acc = resolve_account(container, account_email)
    mappings = AccountRepository(container.db).list_label_mappings(acc.id, active_only=active_only)
    cp_by_id = {
        cp.label_mapping_id: cp
        for cp in SyncCheckpointRepository(container.db).list_checkpoints_by_account(acc.id)
    }
    return MappingsListResponse(
        account_email=acc.email_address,
        mappings=[_to_mapping_out(m, cp_by_id.get(m.id)) for m in mappings],
    )


@router.post(
    "/mappings",
    response_model=LabelMappingOut,
    status_code=201,
    dependencies=[Depends(verify_local_token)],
)
def upsert_mapping(
    body: LabelMappingCreateRequest,
    container: APIContainer = Depends(get_container),
) -> LabelMappingOut:
    bank_code = body.bank_code.strip().lower()
    if not container.registry.has_bank(bank_code):
        raise APIError(404, "NOT_FOUND", f"El banco '{body.bank_code}' no esta registrado en BankRegistry.")

    acc_repo = AccountRepository(container.db)
    if body.account_email and body.account_email.strip():
        acc = acc_repo.get_or_create_gmail_account(body.account_email)
    else:
        acc = resolve_account(container)

    saved = acc_repo.upsert_label_mapping(
        acc.id,
        BankLabelMapping(
            label_id=body.label_id.strip(),
            label_name=body.label_name.strip(),
            bank_code=bank_code,
        ),
        allow_bank_reassignment=body.allow_bank_reassignment,
    )
    cp = SyncCheckpointRepository(container.db).get_checkpoint(acc.id, saved.id)
    return _to_mapping_out(saved, cp)


@router.delete(
    "/mappings/{mapping_id}",
    dependencies=[Depends(verify_local_token)],
)
def deactivate_mapping(
    mapping_id: int,
    account_email: str | None = Query(default=None),
    container: APIContainer = Depends(get_container),
) -> dict[str, bool | int]:
    acc = resolve_account(container, account_email)
    acc_repo = AccountRepository(container.db)
    mappings = acc_repo.list_label_mappings(acc.id, active_only=False)
    target = next((m for m in mappings if m.id == mapping_id), None)
    if target is None:
        raise APIError(404, "NOT_FOUND", f"No existe la asociacion id={mapping_id}.")
    deactivated = acc_repo.deactivate_label_mapping(acc.id, target.label_id)
    return {"mapping_id": mapping_id, "deactivated": deactivated}
