"""Endpoint de salud y verificacion de arranque del API local."""

from fastapi import APIRouter, Depends

from api.dependencies import APIContainer, get_container
from api.schemas import HealthResponse
from config.settings import PARSER_VERSION

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health_check(container: APIContainer = Depends(get_container)) -> HealthResponse:
    # Verificacion ligera sin cargar registros a memoria
    row = container.db.get_connection().execute("SELECT 1;").fetchone()
    return HealthResponse(
        status="ok",
        parser_version=PARSER_VERSION,
        db_ready=row is not None,
        interrupted_jobs_recovered=container.interrupted_jobs_recovered,
    )
