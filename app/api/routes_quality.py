"""质量分析路由：批量分析、报告查询、二次加工出稿。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..analysis import AnalysisFailed, AnalyzerUnavailable
from ..core.db import get_session
from ..core.logging import get_logger
from ..core.schemas import (
    DraftOut,
    QualityAnalyzeIn,
    QualityAnalyzeOut,
    QualityReportListOut,
    QualityReportOut,
    RefineIn,
)
from ..services import compose, quality

router = APIRouter(tags=["quality"])
log = get_logger("api.quality")


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AnalyzerUnavailable):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, AnalysisFailed):
        return HTTPException(status_code=502, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (quality.QualityRejected, compose.ComposeRejected)):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.post("/api/quality/analyze", response_model=QualityAnalyzeOut)
def analyze(payload: QualityAnalyzeIn | None = None,
            session: Session = Depends(get_session)) -> QualityAnalyzeOut:
    body = payload or QualityAnalyzeIn()
    try:
        counts = quality.analyze_batch(session, limit=body.limit, force=body.force)
    except (AnalyzerUnavailable, AnalysisFailed) as exc:
        raise _map_error(exc) from exc
    return QualityAnalyzeOut(**counts)


@router.get("/api/quality/reports", response_model=QualityReportListOut)
def reports(
    verdict: str | None = Query(default=None),
    min_total: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> QualityReportListOut:
    total, rows = quality.list_reports(session, verdict=verdict, min_total=min_total,
                                       limit=limit, offset=offset)
    return QualityReportListOut(total=total,
                                items=[QualityReportOut.model_validate(row) for row in rows])


@router.get("/api/items/{item_id}/quality", response_model=QualityReportOut)
def item_quality(item_id: int, session: Session = Depends(get_session)) -> QualityReportOut:
    row = quality.report_for(session, item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="该素材还没有质量报告")
    return QualityReportOut.model_validate(row)


@router.post("/api/items/{item_id}/refine", response_model=DraftOut)
def refine(item_id: int, payload: RefineIn | None = None,
           session: Session = Depends(get_session)) -> DraftOut:
    body = payload or RefineIn()
    try:
        draft = quality.refine(session, item_id, force=body.force)
    except (AnalyzerUnavailable, AnalysisFailed, LookupError,
            quality.QualityRejected, compose.ComposeRejected) as exc:
        raise _map_error(exc) from exc
    return DraftOut.model_validate(draft)
