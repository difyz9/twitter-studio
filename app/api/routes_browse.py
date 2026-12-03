"""采集路由与素材浏览：只做参数校验 + 调 service。"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.models import Distribution, Draft
from ..core.schemas import (
    BrowseOut,
    BrowseSearchIn,
    BrowseUsersIn,
    DraftMini,
    ItemDetailOut,
    ItemListOut,
    ItemOut,
    ItemStatsOut,
)
from ..providers.opencli import OpenCLIError
from ..services import browse

router = APIRouter(tags=["browse"])

ItemSource = Literal["search", "users", "trending"]
ItemStatus = Literal["new", "drafted"]


def _item_out(item, draft_id: int | None = None,
              distributions: dict[str, str] | None = None) -> ItemOut:
    return ItemOut(
        id=item.id,
        source=item.source,
        url=item.source_url,
        author=item.author,
        text=item.body,
        created_at=item.published_at,
        metrics=item.metrics or {},
        media=list(item.media or []),
        media_local=list(item.media_local or []),
        status=item.status,
        first_seen_at=item.first_seen_at,
        published_at=item.published_at,
        query=item.query or "",
        draft_id=draft_id,
        quality_total=item.quality_total,
        quality_verdict=item.quality_verdict or "",
        distributions=distributions or {},
    )


def _distribution_map(session: Session, item_ids: list[int]) -> dict[int, dict[str, str]]:
    if not item_ids:
        return {}
    rows = session.execute(
        select(Distribution.item_id, Distribution.target, Distribution.status)
        .where(Distribution.item_id.in_(item_ids))
    ).all()
    result: dict[int, dict[str, str]] = {}
    for item_id, target, status in rows:
        result.setdefault(item_id, {})[target] = status
    return result


def _draft_ids(session: Session, items) -> dict[int, int]:
    """本页素材各自的最新草稿 id。"""
    ids = [item.id for item in items]
    if not ids:
        return {}
    rows = session.execute(
        select(Draft.item_id, func.max(Draft.id))
        .where(Draft.item_id.in_(ids))
        .group_by(Draft.item_id)
    ).all()
    return {item_id: draft_id for item_id, draft_id in rows}


def _handle(exc: OpenCLIError) -> HTTPException:
    return HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}")


@router.post("/api/browse/search", response_model=BrowseOut)
def browse_search(payload: BrowseSearchIn, session: Session = Depends(get_session)) -> BrowseOut:
    try:
        result = browse.browse_search(session, payload.query, payload.limit)
    except OpenCLIError as exc:
        raise _handle(exc) from exc
    return BrowseOut(
        stored=result["stored"],
        skipped=result["skipped"],
        items=[_item_out(item) for item in result["items"]],
    )


@router.post("/api/browse/users", response_model=BrowseOut)
def browse_users(payload: BrowseUsersIn, session: Session = Depends(get_session)) -> BrowseOut:
    try:
        result = browse.browse_users(session, payload.users, payload.limit)
    except OpenCLIError as exc:
        raise _handle(exc) from exc
    return BrowseOut(
        stored=result["stored"],
        skipped=result["skipped"],
        items=[_item_out(item) for item in result["items"]],
    )


@router.get("/api/items/stats", response_model=ItemStatsOut)
def item_stats(session: Session = Depends(get_session)) -> ItemStatsOut:
    return ItemStatsOut(**browse.item_stats(session))


@router.get("/api/items", response_model=ItemListOut)
def list_items(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=200),
    source: ItemSource | None = Query(default=None),
    status: ItemStatus | None = Query(default=None),
    verdict: str | None = Query(default=None, description="publish|maybe|skip"),
    min_quality: float | None = Query(default=None, ge=0, le=100),
    since: str | None = Query(default=None, description="ISO 时间，过滤 first_seen_at >="),
    has_image: bool = Query(default=False, description="只返回带可显示图片（含视频封面）的素材"),
    session: Session = Depends(get_session),
) -> ItemListOut:
    since_dt: datetime | None = None
    if since:
        try:
            # `+` 在 query 里常被解码成空格，这里兼容一下
            since_dt = datetime.fromisoformat(since.replace("Z", "+00:00").replace(" ", "+"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"since 不是合法 ISO 时间: {since}") from exc

    total, rows = browse.list_items(
        session, limit=limit, offset=offset, q=q, source=source, status=status,
        verdict=verdict, min_quality=min_quality, since=since_dt, has_image=has_image
    )
    draft_map = _draft_ids(session, rows)
    distribution_map = _distribution_map(session, [item.id for item in rows])
    return ItemListOut(
        total=total,
        items=[
            _item_out(item, draft_map.get(item.id), distribution_map.get(item.id))
            for item in rows
        ],
    )


@router.get("/api/items/{item_id}", response_model=ItemDetailOut)
def item_detail(item_id: int, session: Session = Depends(get_session)) -> ItemDetailOut:
    item = browse.get_item(session, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="item 不存在")

    drafts = list(
        session.scalars(
            select(Draft).where(Draft.item_id == item.id).order_by(Draft.id.desc()).limit(5)
        )
    )
    base = _item_out(
        item,
        drafts[0].id if drafts else None,
        _distribution_map(session, [item.id]).get(item.id),
    )
    return ItemDetailOut(
        **base.model_dump(),
        drafts=[DraftMini(id=d.id, status=d.status, body=d.body, score=d.score) for d in drafts],
    )
