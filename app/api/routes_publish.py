"""发布路由。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.models import Draft
from ..core.schemas import PublishListOut, PublishOut, PublishRequest
from ..services import publish

router = APIRouter(tags=["publish"])


def _to_out(record, pending: bool = False) -> PublishOut:
    return PublishOut(
        id=record.id,
        draft_id=record.draft_id,
        tweet_url=record.tweet_url,
        mode=record.mode,
        # dry-run 从来没核对过，回 None 而不是 true
        verified=record.verified if record.mode == "live" else None,
        pending=pending,
        created_at=record.created_at,
    )


@router.post("/api/drafts/{draft_id}/publish", response_model=PublishOut)
def publish_draft(
    draft_id: int,
    payload: PublishRequest | None = None,
    session: Session = Depends(get_session),
) -> PublishOut:
    force = bool(payload.force) if payload is not None else False
    try:
        record = publish.publish_draft(session, draft_id, force=force)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except publish.PublishRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except publish.PublishFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    draft = session.get(Draft, draft_id)
    pending = bool(draft is not None and draft.status == publish.PENDING_VERIFY_STATUS)
    return _to_out(record, pending=pending)


@router.get("/api/publishes", response_model=PublishListOut)
def list_publishes(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> PublishListOut:
    total, rows = publish.list_publishes(session, limit=limit, offset=offset)
    return PublishListOut(total=total, items=[_to_out(record) for record in rows])
