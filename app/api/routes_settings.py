"""设置、调度任务清单与页面手动触发。"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.db import get_session
from ..core.schemas import JobRunOut, JobsOut, SettingsIn, SettingsOut
from ..providers.opencli import OpenCLIError
from ..scheduler import JobBusy, JobUnknown, jobs_snapshot, run_manual_job
from ..services import stats

router = APIRouter(tags=["settings"])


def _settings_out(caps: dict) -> SettingsOut:
    return SettingsOut(
        **caps,
        dry_run=settings.dry_run,
        publish_username=settings.publish_username,
        llm_configured=bool(settings.deepseek_api_key.strip()),
        image_configured=bool(settings.kie_api_key.strip()),
        auto_approve=settings.auto_approve,
        auto_approve_min_score=settings.auto_approve_min_score,
    )


@router.get("/api/settings", response_model=SettingsOut)
def get_settings(session: Session = Depends(get_session)) -> SettingsOut:
    return _settings_out(stats.load_caps(session))


@router.put("/api/settings", response_model=SettingsOut)
def update_settings(payload: SettingsIn, session: Session = Depends(get_session)) -> SettingsOut:
    caps = stats.save_caps(session, payload.model_dump(exclude_none=True))
    return _settings_out(caps)


@router.get("/api/jobs", response_model=JobsOut)
def list_jobs() -> JobsOut:
    return JobsOut(**jobs_snapshot())


@router.post("/api/jobs/{job_id}/run", response_model=JobRunOut)
def run_job(job_id: str) -> JobRunOut:
    """只允许只读任务从页面触发；publish/engage 一律 400。"""
    try:
        result = run_manual_job(job_id)
    except JobUnknown as exc:
        raise HTTPException(status_code=400, detail="该任务不允许从页面触发") from exc
    except JobBusy as exc:
        raise HTTPException(status_code=409, detail=f"{job_id} 正在运行，稍后再试") from exc
    except OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    return JobRunOut(**result)
