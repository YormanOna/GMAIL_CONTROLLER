"""Endpoints de consulta paginada (solo limit/offset), detalle, resumen y omitidos."""

from fastapi import APIRouter, Depends, Query

from api.dependencies import APIContainer, get_container, resolve_account
from api.errors import APIError
from api.schemas import (
    SkippedEmailOut,
    SkippedEmailsResponse,
    SummaryResponse,
    TransactionDetailOut,
    TransactionItemOut,
    TransactionsPageResponse,
)
from config.settings import API_MAX_PAGE_LIMIT
from services.own_account_service import OwnAccountService
from storage.repositories.email_repo import EmailRepository
from storage.repositories.transaction_repo import TransactionRepository

router = APIRouter(prefix="/api", tags=["transactions"])


def _row_to_item_out(row: dict) -> TransactionItemOut:
    return TransactionItemOut(
        id=int(row["id"]),
        account_id=int(row["account_id"]),
        email_id=str(row["email_id"]),
        item_index=int(row["item_index"]),
        bank_code=str(row["bank_code"]),
        bank_name=str(row["bank_name"]),
        notification_type=str(row["notification_type"]),
        transaction_type=str(row["transaction_type"]),
        direction=str(row["direction"]),
        amount=str(row["amount_str"]),
        currency=str(row["currency"]),
        currency_source=str(row["currency_source"]),
        source_account_masked=row.get("source_account_masked"),
        destination_account_masked=row.get("destination_account_masked"),
        destination_bank=row.get("destination_bank"),
        card_number_masked=row.get("card_number_masked"),
        merchant=row.get("merchant"),
        atm_location=row.get("atm_location"),
        service_provider=row.get("service_provider"),
        service_reference=row.get("service_reference"),
        base_amount=str(row["base_amount_str"]) if row.get("base_amount_str") is not None else None,
        fee_amount=str(row["fee_amount_str"]) if row.get("fee_amount_str") is not None else None,
        beneficiary=row.get("beneficiary"),
        description=row.get("description"),
        reference=row.get("reference"),
        transaction_date=row.get("transaction_date"),
        transaction_time=row.get("transaction_time"),
        email_date_iso=row.get("email_date_iso"),
        source_own_account_id=row.get("source_own_account_id"),
        destination_own_account_id=row.get("destination_own_account_id"),
        own_card_id=row.get("own_card_id"),
        account_relationship=str(row["account_relationship"]),
        is_internal_transfer=bool(row.get("is_internal_transfer")),
    )


@router.get("/transactions", response_model=TransactionsPageResponse)
def list_transactions(
    account_email: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=API_MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    bank_code: str | None = Query(default=None),
    label_id: str | None = Query(default=None),
    transaction_type: str | None = Query(default=None),
    account_relationship: str | None = Query(default=None),
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    search: str | None = Query(default=None, max_length=120),
    container: APIContainer = Depends(get_container),
) -> TransactionsPageResponse:
    """Lista movimientos paginados estrictamente con limit/offset (orden fecha desc, id desc)."""
    acc = resolve_account(container, account_email)
    tx_repo = TransactionRepository(container.db)
    total = tx_repo.count_transactions(
        acc.id,
        bank_code=bank_code,
        label_id=label_id,
        transaction_type=transaction_type,
        account_relationship=account_relationship,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )
    rows = tx_repo.list_transactions_page(
        acc.id,
        limit=limit,
        offset=offset,
        bank_code=bank_code,
        label_id=label_id,
        transaction_type=transaction_type,
        account_relationship=account_relationship,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )
    items = [_row_to_item_out(r) for r in rows]
    return TransactionsPageResponse(
        account_email=acc.email_address,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.get("/transactions/{transaction_id}", response_model=TransactionDetailOut)
def get_transaction_detail(
    transaction_id: int,
    account_email: str | None = Query(default=None),
    container: APIContainer = Depends(get_container),
) -> TransactionDetailOut:
    """Devuelve detalle completo del movimiento con texto limpio sanitizado bajo demanda."""
    acc = resolve_account(container, account_email)
    row = TransactionRepository(container.db).get_transaction_detail(acc.id, transaction_id)
    if row is None:
        raise APIError(404, "NOT_FOUND", f"No existe el movimiento id={transaction_id}.")
    base = _row_to_item_out(row)
    return TransactionDetailOut(
        **base.model_dump(),
        email_subject=row.get("email_subject"),
        email_sender=row.get("email_sender"),
        email_snippet=row.get("email_snippet"),
        mapping_label_id=row.get("mapping_label_id"),
        mapping_label_name=row.get("mapping_label_name"),
        email_parse_status=row.get("email_parse_status"),
        parser_version=str(row["parser_version"]),
        sanitized_clean_content=row.get("sanitized_clean_content"),
    )


@router.get("/summary", response_model=SummaryResponse)
def get_summary(
    account_email: str | None = Query(default=None),
    bank_code: str | None = Query(default=None),
    label_id: str | None = Query(default=None),
    container: APIContainer = Depends(get_container),
) -> SummaryResponse:
    """Totales financieros exactos en Decimal serializados como texto (nunca float)."""
    acc = resolve_account(container, account_email)
    tx_repo = TransactionRepository(container.db)
    email_repo = EmailRepository(container.db)
    own_service = OwnAccountService(container.db, tx_repo=tx_repo)

    total_tx = tx_repo.count_transactions(acc.id, bank_code=bank_code, label_id=label_id)
    raw_totals = tx_repo.summarize_totals(acc.id, bank_code=bank_code, label_id=label_id)
    ex_internal = tx_repo.summarize_totals(
        acc.id,
        bank_code=bank_code,
        label_id=label_id,
        exclude_internal=True,
    )
    rel_raw = own_service.summarize_by_relationship(acc.id)

    def _serialize_curr_dir(data: dict) -> dict[str, dict[str, str]]:
        return {
            curr: {d: str(amt) for d, amt in sorted(dirs.items())}
            for curr, dirs in sorted(data.items())
        }

    return SummaryResponse(
        account_email=acc.email_address,
        total_transactions=total_tx,
        totals_by_currency_direction=_serialize_curr_dir(raw_totals),
        totals_excluding_internal=_serialize_curr_dir(ex_internal),
        totals_by_relationship={
            rel: _serialize_curr_dir(curr_map) for rel, curr_map in sorted(rel_raw.items())
        },
        counts_by_transaction_type=tx_repo.count_by_transaction_type(
            acc.id,
            bank_code=bank_code,
            label_id=label_id,
        ),
        email_status_counts=email_repo.count_status_by_account(acc.id, label_id=label_id),
    )


@router.get("/emails/skipped", response_model=SkippedEmailsResponse)
def list_skipped_emails(
    account_email: str | None = Query(default=None),
    label_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=API_MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    container: APIContainer = Depends(get_container),
) -> SkippedEmailsResponse:
    """Lista paginada de correos omitidos/no transaccionales (OTP siempre redactado)."""
    acc = resolve_account(container, account_email)
    rows, total = EmailRepository(container.db).list_skipped_emails(
        acc.id,
        label_id=label_id,
        limit=limit,
        offset=offset,
    )
    items = [
        SkippedEmailOut(
            email_id=str(r["email_id"]),
            label_id=str(r["label_id"]),
            label_name=r.get("label_name"),
            bank_code=str(r["bank_code"]),
            validation_status=str(r["validation_status"]),
            notification_type=str(r["notification_type"]),
            is_transactional=bool(r["is_transactional"]),
            cleaning_status=str(r["cleaning_status"]),
            parse_status=str(r["parse_status"]),
            parse_errors=[str(e) for e in r.get("parse_errors", [])],
            parser_version=str(r["parser_version"]),
            sender=str(r["sender"]),
            subject=str(r["subject"]),
            email_date_iso=r.get("email_date_iso"),
            snippet=str(r["snippet"]),
        )
        for r in rows
    ]
    return SkippedEmailsResponse(
        account_email=acc.email_address,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )
