"""互动路由。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.schemas import (
    CandidateOut,
    EngageOut,
    EngageQueueListOut,
    EngageQueueOut,
    EngagementListOut,
    FeedCandidateOut,
    FeedOut,
    QueueApproveIn,
    QueueSyncIn,
    QueueSyncOut,
    ReplyIn,
)
from ..providers.llm import LLMNotConfigured
from ..providers.opencli import OpenCLIError
from ..services import engage, engage_queue, feed

router = APIRouter(tags=["engage"])


@router.get("/api/engage/feed", response_model=FeedOut)
def feed_preview(
    refresh: bool = Query(default=False, description="跳过缓存，立即重扫"),
    limit: int = Query(default=10, ge=1, le=50),
    session: Session = Depends(get_session),
) -> FeedOut:
    """只读：把信息流里值得回的帖子按分数排好；不写库、不发送。"""
    try:
        result = feed.feed_cache.get(session, refresh=refresh)
    except OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    rows = result["candidates"][:limit]
    return FeedOut(
        generated_at=result["generated_at"],
        sources=result["sources"],
        fetched=result["fetched"],
        kept=result["kept"],
        min_score=result["min_score"],
        skipped=result["skipped"],
        errors=result["errors"],
        candidates=[FeedCandidateOut(**row) for row in rows],
    )


@router.get("/api/engage/queue", response_model=EngageQueueListOut)
def queue_list(
    status: str | None = Query(default="queued"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> EngageQueueListOut:
    total, rows = engage_queue.list_queue(
        session, status=status or None, limit=limit, offset=offset
    )
    return EngageQueueListOut(
        total=total, items=[EngageQueueOut.model_validate(row) for row in rows]
    )


@router.post("/api/engage/queue/sync", response_model=QueueSyncOut)
def queue_sync(
    payload: QueueSyncIn, session: Session = Depends(get_session)
) -> QueueSyncOut:
    """扫描一轮信息流并入队；仍然不发回复。"""
    try:
        result = engage_queue.sync(session, limit=payload.limit, enrich=payload.enrich)
    except OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    return QueueSyncOut(**result)


@router.post("/api/engage/queue/{queue_id}/approve", response_model=EngageQueueOut)
def queue_approve(
    queue_id: int,
    payload: QueueApproveIn | None = None,
    session: Session = Depends(get_session),
) -> EngageQueueOut:
    text = (payload.text if payload else None) or None
    try:
        row = engage_queue.approve(session, queue_id, text=text)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (engage_queue.QueueRejected, engage.EngageRejected) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except engage.EngageFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return EngageQueueOut.model_validate(row)


@router.post("/api/engage/queue/{queue_id}/reject", response_model=EngageQueueOut)
def queue_reject(queue_id: int, session: Session = Depends(get_session)) -> EngageQueueOut:
    try:
        row = engage_queue.reject(session, queue_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except engage_queue.QueueRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return EngageQueueOut.model_validate(row)


@router.get("/api/engage/candidates", response_model=list[CandidateOut])
def candidates(session: Session = Depends(get_session)) -> list[CandidateOut]:
    try:
        rows = engage.candidate_cache.get(session)
    except engage.CandidateCooldown as exc:
        raise HTTPException(
            status_code=429, detail=str(exc), headers={"Retry-After": str(exc.retry_after)}
        ) from exc
    except OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    return [CandidateOut(**row) for row in rows]


@router.post("/api/engage/reply", response_model=EngageOut)
def reply(payload: ReplyIn, session: Session = Depends(get_session)) -> EngageOut:
    try:
        kind, tweet_id, author = engage.parse_candidate_id(payload.candidate_id)
    except engage.EngageRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    candidate = {
        "candidate_id": payload.candidate_id,
        "kind": kind,
        "author": author,
        "url": engage.candidate_url(author, tweet_id),
        "text": payload.text or "",
    }
    if not candidate["text"]:
        raise HTTPException(status_code=422, detail="缺少帖子正文，无法生成回复；请同时传 text")
    try:
        record = engage.reply_to(session, candidate, payload.text)
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except engage.EngageRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except engage.EngageFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return EngageOut(
        id=record.id,
        target=record.target,
        post_url=record.post_url,
        body=record.body,
        mode=record.mode,
        created_at=record.created_at,
    )


@router.get("/api/engagements", response_model=EngagementListOut)
def list_engagements(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> EngagementListOut:
    total, rows = engage.list_engagements(session, limit=limit, offset=offset)
    return EngagementListOut(
        total=total,
        items=[
            EngageOut(
                id=record.id,
                target=record.target,
                post_url=record.post_url,
                body=record.body,
                mode=record.mode,
                created_at=record.created_at,
            )
            for record in rows
        ],
    )
