"""增长闭环路由：话题榜、桶权重、下一帖计划。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.models import Topic
from ..core.schemas import (
    DailyReportIn,
    DailyReportOut,
    DailyReportStatsOut,
    GrowthCandidateOut,
    GrowthPerformanceOut,
    GrowthPlanIn,
    GrowthNextOut,
    GrowthSummaryOut,
    StyleSummaryOut,
    TopicListOut,
    TopicOut,
    TopicRefreshIn,
    TopicRefreshOut,
    WeightsIn,
    WeightsOut,
)
from ..providers import llm, opencli
from ..services import compose, growth, report, topics

router = APIRouter(tags=["growth"])


@router.get("/api/topics", response_model=TopicListOut)
def list_topics(
    bucket: str | None = Query(default=None),
    min_score: float | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> TopicListOut:
    total, rows = topics.list_topics(session, bucket=bucket, min_score=min_score,
                                     limit=limit, offset=offset)
    return TopicListOut(total=total, items=[TopicOut.model_validate(row) for row in rows])


@router.post("/api/topics/refresh", response_model=TopicRefreshOut)
def refresh_topics(payload: TopicRefreshIn | None = None,
                   session: Session = Depends(get_session)) -> TopicRefreshOut:
    limit = payload.limit if payload is not None else 20
    try:
        result = topics.refresh_from_trending(session, opencli.get_provider(), limit=limit)
    except opencli.OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    return TopicRefreshOut(**result)


@router.get("/api/growth/summary", response_model=GrowthSummaryOut)
def growth_summary(session: Session = Depends(get_session)) -> GrowthSummaryOut:
    return GrowthSummaryOut(**growth.summary(session))


def _candidate_out(session: Session, candidate) -> GrowthCandidateOut:
    topic = session.get(Topic, candidate.topic_id)
    return GrowthCandidateOut(
        topic=(topic.label or topic.key) if topic else "",
        bucket=topic.bucket if topic else "其他",
        score=round(candidate.score, 2),
        confidence=topic.confidence if topic else "low",
        reason=candidate.reason,
        stance=candidate.stance,
        explore_slot=bool(candidate.explore_slot),
    )


def _today_payload(session: Session, candidates, *, planned: bool, hint: str | None = None):
    return GrowthNextOut(
        candidates=[_candidate_out(session, row) for row in candidates],
        planned=planned,
        hint=hint,
    )


@router.get("/api/growth/next", response_model=GrowthNextOut)
def growth_next(session: Session = Depends(get_session)) -> GrowthNextOut:
    """只读：返回当天已有候选，绝不写库。"""
    rows = growth.list_planned(session)
    if not rows:
        return _today_payload(session, [], planned=False, hint="先生成今日计划")
    return _today_payload(session, rows, planned=True)


@router.post("/api/growth/plan", response_model=GrowthNextOut)
def growth_plan(payload: GrowthPlanIn | None = None,
                session: Session = Depends(get_session)) -> GrowthNextOut:
    body = payload or GrowthPlanIn()
    rows = growth.plan_next(session, n=body.n, force=body.force)
    return _today_payload(session, rows, planned=True)


@router.get("/api/growth/performance", response_model=list[GrowthPerformanceOut])
def growth_performance(limit: int = Query(default=20, ge=1, le=100),
                       session: Session = Depends(get_session)) -> list[GrowthPerformanceOut]:
    return [GrowthPerformanceOut(**row) for row in growth.performance(session, limit=limit)]


@router.get("/api/reports/daily", response_model=DailyReportStatsOut)
def daily_report_preview(
    date: str | None = Query(default=None, description="YYYY-MM-DD，默认昨天"),
    session: Session = Depends(get_session),
) -> DailyReportStatsOut:
    """只读：返回某天的复盘数据，不调模型、不写库。"""
    try:
        return DailyReportStatsOut(**report.collect(session, day=date))
    except report.ReportRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/reports/daily", response_model=DailyReportOut)
def daily_report(
    payload: DailyReportIn | None = None,
    session: Session = Depends(get_session),
) -> DailyReportOut:
    body = payload or DailyReportIn()
    try:
        draft, stats = report.generate_daily(session, day=body.date, force=body.force)
    except llm.LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (report.ReportRejected, compose.ComposeRejected) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except report.ReportFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return DailyReportOut(draft_id=draft.id, stats=DailyReportStatsOut(**stats))


@router.get("/api/growth/styles", response_model=StyleSummaryOut)
def growth_styles(session: Session = Depends(get_session)) -> StyleSummaryOut:
    """格式权重：choice / tip / showcase / progress 的每千曝光涨粉估计。"""
    return StyleSummaryOut(**growth.style_summary(session))


@router.get("/api/growth/weights", response_model=WeightsOut)
def get_weights(session: Session = Depends(get_session)) -> WeightsOut:
    return WeightsOut(explore_rate=growth.explore_rate(session))


@router.put("/api/growth/weights", response_model=WeightsOut)
def put_weights(payload: WeightsIn, session: Session = Depends(get_session)) -> WeightsOut:
    return WeightsOut(explore_rate=growth.set_explore_rate(session, payload.explore_rate))
