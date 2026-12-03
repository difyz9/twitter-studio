"""草稿路由：出稿与审核。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.schemas import DraftIn, DraftListOut, DraftOut
from ..providers.llm import LLMNotConfigured
from ..services import compose, growth
from ..services.publish import PublishRejected, approve_draft

router = APIRouter(tags=["drafts"])


@router.post("/api/drafts", response_model=DraftOut, status_code=201)
def create_draft(payload: DraftIn, session: Session = Depends(get_session)) -> DraftOut:
    try:
        draft = compose.create_draft(session, payload.item_id, style=payload.style)
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except compose.ComposeRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except compose.ComposeFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    # 闭环：出稿成功说明这条候选被用掉了
    growth.mark_used(session, payload.item_id)
    return DraftOut.model_validate(draft)


@router.get("/api/drafts", response_model=DraftListOut)
def list_drafts(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> DraftListOut:
    total, rows = compose.list_drafts(session, status=status, limit=limit, offset=offset)
    return DraftListOut(total=total, items=[DraftOut.model_validate(d) for d in rows])


@router.post("/api/drafts/{draft_id}/approve", response_model=DraftOut)
def approve(draft_id: int, session: Session = Depends(get_session)) -> DraftOut:
    try:
        draft = approve_draft(session, draft_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PublishRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return DraftOut.model_validate(draft)
