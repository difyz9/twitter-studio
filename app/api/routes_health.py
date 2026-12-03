"""健康检查与总览。"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.db import get_session
from ..core.schemas import HealthOut, StatusOut
from ..services import stats

router = APIRouter(tags=["health"])


def _db_label() -> str:
    scheme = settings.sqlalchemy_url.split(":", 1)[0].lower()
    if scheme.startswith("sqlite"):
        return "sqlite"
    if "postgres" in scheme:
        return "postgresql"
    return scheme


@router.get("/api/health", response_model=HealthOut)
def health() -> HealthOut:
    return HealthOut(
        status="ok",
        version=settings.version,
        dry_run=settings.dry_run,
        database=_db_label(),
        scheduler=settings.scheduler,
        opencli_profile_set=bool(settings.opencli_profile.strip()),
        publish_username=settings.publish_username,
        live_publishing=settings.live_publishing,
    )


@router.get("/api/status", response_model=StatusOut)
def status(session: Session = Depends(get_session)) -> StatusOut:
    return StatusOut(**stats.snapshot(session))
