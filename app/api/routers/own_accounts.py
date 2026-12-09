"""Endpoints para cuentas propias, tarjetas vinculadas y conciliacion estricta."""

from fastapi import APIRouter, Depends, Query

from api.dependencies import APIContainer, get_container, resolve_account, verify_local_token
from api.errors import APIError
from api.schemas import (
    BankCompleteRequest,
    BankProfileOut,
    OwnAccountCreateRequest,
    OwnAccountOut,
    OwnCardCreateRequest,
    OwnCardOut,
    ReconcileRequest,
    ReconciliationReportOut,
)
from services.own_account_service import OwnAccountService

router = APIRouter(prefix="/api", tags=["own-accounts"])


@router.get("/own-accounts", response_model=list[OwnAccountOut])
def list_own_accounts(
    bank_code: str | None = Query(default=None),
    container: APIContainer = Depends(get_container),
) -> list[OwnAccountOut]:
    records = OwnAccountService(container.db).list_accounts(bank_code=bank_code)
    return [
        OwnAccountOut(
            id=r.id,
            bank_code=r.bank_code,
            account_type=r.account_type,
            account_number_masked=r.account_number_masked,
            last4=r.last4,
            alias=r.alias,
            currency=r.currency,
            is_active=r.is_active,
            created_at_utc=r.created_at_utc,
            updated_at_utc=r.updated_at_utc,
        )
        for r in records
    ]


@router.post(
    "/own-accounts",
    response_model=OwnAccountOut,
    status_code=201,
    dependencies=[Depends(verify_local_token)],
)
def create_own_account(
    body: OwnAccountCreateRequest,
    container: APIContainer = Depends(get_container),
) -> OwnAccountOut:
    bank_code = body.bank_code.strip().lower()
    if not container.registry.has_bank(bank_code):
        raise APIError(404, "NOT_FOUND", f"El banco '{body.bank_code}' no esta registrado.")
    rec = OwnAccountService(container.db).register_account(
        bank_code=bank_code,
        account_type=body.account_type,
        account_number_masked=body.account_number_masked,
        alias=body.alias,
        currency=body.currency,
    )
    return OwnAccountOut(
        id=rec.id,
        bank_code=rec.bank_code,
        account_type=rec.account_type,
        account_number_masked=rec.account_number_masked,
        last4=rec.last4,
        alias=rec.alias,
        currency=rec.currency,
        is_active=rec.is_active,
        created_at_utc=rec.created_at_utc,
        updated_at_utc=rec.updated_at_utc,
    )


@router.get("/own-cards", response_model=list[OwnCardOut])
def list_own_cards(
    bank_code: str | None = Query(default=None),
    container: APIContainer = Depends(get_container),
) -> list[OwnCardOut]:
    records = OwnAccountService(container.db).list_cards(bank_code=bank_code)
    return [
        OwnCardOut(
            id=c.id,
            bank_code=c.bank_code,
            card_type=c.card_type,
            card_number_masked=c.card_number_masked,
            last4=c.last4,
            alias=c.alias,
            linked_own_account_id=c.linked_own_account_id,
            is_active=c.is_active,
            created_at_utc=c.created_at_utc,
            updated_at_utc=c.updated_at_utc,
        )
        for c in records
    ]


@router.post(
    "/own-cards",
    response_model=OwnCardOut,
    status_code=201,
    dependencies=[Depends(verify_local_token)],
)
def create_own_card(
    body: OwnCardCreateRequest,
    container: APIContainer = Depends(get_container),
) -> OwnCardOut:
    bank_code = body.bank_code.strip().lower()
    if not container.registry.has_bank(bank_code):
        raise APIError(404, "NOT_FOUND", f"El banco '{body.bank_code}' no esta registrado.")
    rec = OwnAccountService(container.db).register_card(
        bank_code=bank_code,
        card_type=body.card_type,
        card_number_masked=body.card_number_masked,
        alias=body.alias,
        linked_own_account_id=body.linked_own_account_id,
    )
    return OwnCardOut(
        id=rec.id,
        bank_code=rec.bank_code,
        card_type=rec.card_type,
        card_number_masked=rec.card_number_masked,
        last4=rec.last4,
        alias=rec.alias,
        linked_own_account_id=rec.linked_own_account_id,
        is_active=rec.is_active,
        created_at_utc=rec.created_at_utc,
        updated_at_utc=rec.updated_at_utc,
    )


@router.get("/own-accounts/profiles", response_model=list[BankProfileOut])
def list_bank_profiles(
    container: APIContainer = Depends(get_container),
) -> list[BankProfileOut]:
    """Lista los perfiles de completitud de cuentas propias registrados por banco."""
    profiles = OwnAccountService(container.db).list_bank_profiles()
    return [
        BankProfileOut(
            bank_code=p.bank_code,
            own_accounts_complete=p.own_accounts_complete,
            updated_at_utc=p.updated_at_utc,
        )
        for p in profiles
    ]


@router.post(
    "/own-accounts/{bank_code}/complete",
    response_model=BankProfileOut,
    dependencies=[Depends(verify_local_token)],
)
def set_bank_own_accounts_complete(
    bank_code: str,
    body: BankCompleteRequest,
    container: APIContainer = Depends(get_container),
) -> BankProfileOut:
    norm_bank = bank_code.strip().lower()
    if not container.registry.has_bank(norm_bank):
        raise APIError(404, "NOT_FOUND", f"El banco '{bank_code}' no esta registrado.")
    rec = OwnAccountService(container.db).set_own_accounts_complete(norm_bank, body.complete)
    return BankProfileOut(
        bank_code=rec.bank_code,
        own_accounts_complete=rec.own_accounts_complete,
        updated_at_utc=rec.updated_at_utc,
    )


@router.post(
    "/reconcile",
    response_model=ReconciliationReportOut,
    dependencies=[Depends(verify_local_token)],
)
def reconcile_transactions(
    body: ReconcileRequest | None = None,
    container: APIContainer = Depends(get_container),
) -> ReconciliationReportOut:
    req = body or ReconcileRequest()
    acc = resolve_account(container, req.account_email)
    rep = OwnAccountService(container.db).reconcile_account_transactions(
        acc.id,
        bank_code=req.bank_code,
    )
    return ReconciliationReportOut(
        total_evaluated=rep.total_evaluated,
        internal_own=rep.internal_own,
        external_outflow=rep.external_outflow,
        external_inflow=rep.external_inflow,
        unknown=rep.unknown,
        ambiguous_matches=rep.ambiguous_matches,
        updated_rows=rep.updated_rows,
    )
