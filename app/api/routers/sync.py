"""Endpoints de sincronizacion progresiva de 50 en 50 y verificacion incremental (Fase 7.2)."""

from fastapi import APIRouter, Depends, Query

from api.dependencies import APIContainer, get_container, resolve_account, verify_local_token
from api.errors import APIError
from api.schemas import (
    SyncCheckNewRequest,
    SyncCheckNewResponse,
    SyncJobCancelResponse,
    SyncJobCreateRequest,
    SyncJobOut,
    SyncJobsPageResponse,
)
from config.settings import API_MAX_PAGE_LIMIT
from storage.repositories.sync_job_repo import SyncJobRecord, SyncJobRepository

router = APIRouter(prefix="/api/sync", tags=["sync"])


def _to_job_out(rec: SyncJobRecord) -> SyncJobOut:
    return SyncJobOut(
        job_id=rec.job_id,
        account_id=rec.account_id,
        label_mapping_id=rec.label_mapping_id,
        label_id=rec.label_id,
        bank_code=rec.bank_code,
        mode=rec.mode,
        batch_size=rec.batch_size,
        status=rec.status,
        stage=rec.stage,
        batch_number=rec.batch_number,
        discovered_ids=rec.discovered_ids,
        skipped_already_processed=rec.skipped_already_processed,
        skipped_conflicts=rec.skipped_conflicts,
        fetched_and_processed=rec.fetched_and_processed,
        new_transactions=rec.new_transactions,
        non_transactional=rec.non_transactional,
        errors_count=rec.errors_count,
        backfill_completed=rec.backfill_completed,
        cancel_requested=rec.cancel_requested,
        error_code=rec.error_code,
        error_message=rec.error_message,
        started_at_utc=rec.started_at_utc,
        finished_at_utc=rec.finished_at_utc,
        updated_at_utc=rec.updated_at_utc,
    )


@router.post(
    "/jobs",
    response_model=SyncJobOut,
    status_code=202,
    dependencies=[Depends(verify_local_token)],
)
def start_sync_job(
    body: SyncJobCreateRequest,
    container: APIContainer = Depends(get_container),
) -> SyncJobOut:
    """Inicia un job en segundo plano con batch_size=50 fijo y lock atomico por etiqueta."""
    rec = container.job_manager.enqueue_job(
        label_id=body.label_id,
        label_name=body.label_name,
        bank_code=body.bank_code,
        account_email=body.account_email,
        mode=body.mode,
        max_batches=body.max_batches,
        allow_bank_reassignment=body.allow_bank_reassignment,
    )
    return _to_job_out(rec)


@router.get("/jobs", response_model=SyncJobsPageResponse)
def list_sync_jobs(
    account_email: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=API_MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    container: APIContainer = Depends(get_container),
) -> SyncJobsPageResponse:
    """Lista paginada (limit/offset) de jobs recientes persistidos en SQLite."""
    acc = resolve_account(container, account_email)
    repo = SyncJobRepository(container.db)
    total = repo.count_jobs(acc.id)
    rows = repo.list_jobs(acc.id, limit=limit, offset=offset)
    items = [_to_job_out(r) for r in rows]
    return SyncJobsPageResponse(
        account_email=acc.email_address,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.get("/jobs/{job_id}", response_model=SyncJobOut)
def get_sync_job(
    job_id: str,
    container: APIContainer = Depends(get_container),
) -> SyncJobOut:
    rec = SyncJobRepository(container.db).get_job(job_id)
    if rec is None:
        raise APIError(404, "NOT_FOUND", f"No existe el job '{job_id}'.")
    return _to_job_out(rec)


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=SyncJobCancelResponse,
    dependencies=[Depends(verify_local_token)],
)
def cancel_sync_job(
    job_id: str,
    container: APIContainer = Depends(get_container),
) -> SyncJobCancelResponse:
    """Solicita cancelacion cooperativa al terminar el bloque de 50 en curso."""
    repo = SyncJobRepository(container.db)
    current = repo.get_job(job_id)
    if current is None:
        raise APIError(404, "NOT_FOUND", f"No existe el job '{job_id}'.")
    requested = repo.request_cancel(job_id)
    refreshed = repo.get_job(job_id) or current
    return SyncJobCancelResponse(
        job_id=job_id,
        cancel_requested=requested or refreshed.cancel_requested,
        status=refreshed.status,
    )


@router.post(
    "/check-new",
    response_model=SyncCheckNewResponse,
    dependencies=[Depends(verify_local_token)],
)
def check_new_emails(
    body: SyncCheckNewRequest | None = None,
    container: APIContainer = Depends(get_container),
) -> SyncCheckNewResponse:
    """Verificacion incremental sincrona (historyId + fallback acotado a 100 msgs / 20s).

    - Usa un lock global no bloqueante: si ya hay un check-new en curso devuelve `in_progress=true`
      sin apilar solicitudes.
    - Si una verificacion tarda mas que el intervalo de polling del front, el cliente debe esperar
      la respuesta antes de programar la siguiente llamada (y pausar mientras exista un job activo).
    - Omite atomica y explicitamente etiquetas con job activo en curso (`JOB_ALREADY_RUNNING`).
    """
    req = body or SyncCheckNewRequest()
    return container.job_manager.run_check_new(
        account_email=req.account_email,
        label_id=req.label_id,
    )
