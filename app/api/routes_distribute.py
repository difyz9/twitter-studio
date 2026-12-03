"""采集素材分发路由：创建草稿、改文案、审核、发布、列表。"""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.db import get_session
from ..core.models import Distribution, Item
from ..core.schemas import (
    DistributionConfigOut,
    DistributionIn,
    DistributionListOut,
    DistributionOut,
    DistributionPatch,
    DistributionPublishIn,
    XhsQrOut,
)
from ..providers import llm, qq, xhs
from ..services import distribute

router = APIRouter(tags=["distribute"])


def _media_urls(row: Distribution) -> list[str]:
    urls = []
    for raw in row.media or []:
        path = Path(str(raw))
        try:
            relative = path.relative_to(settings.media_dir)
        except ValueError:
            continue
        urls.append(f"/media/{relative.as_posix()}")
    return urls


def _out(session: Session, row: Distribution) -> DistributionOut:
    item = session.get(Item, row.item_id)
    return DistributionOut(
        id=row.id,
        item_id=row.item_id,
        target=row.target,
        title=row.title or "",
        caption=row.caption,
        tags=list(row.tags or []),
        media_urls=_media_urls(row),
        status=row.status,
        mode=row.mode,
        remote_url=row.remote_url,
        verified=row.verified,
        error=row.error,
        item_author=item.author if item else "",
        item_url=item.source_url if item else "",
        created_at=row.created_at,
        published_at=row.published_at,
    )


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, distribute.DistributionRejected):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, llm.LLMNotConfigured):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/api/distributions/config", response_model=DistributionConfigOut)
def config() -> DistributionConfigOut:
    client = qq.get_client()
    xhs_client = xhs.get_client()
    xhs_available = xhs_client.available()
    return DistributionConfigOut(
        allow_source_media=settings.allow_source_media,
        qq_configured=client.configured,
        qq_hint=client.missing,
        x_live=settings.live_publishing,
        xhs_available=xhs_available,
        xhs_hint="MCP 在线；发布前需在小红书登录"
        if xhs_available
        else f"小红书 MCP 未连接（{settings.xhs_mcp_url}）",
        xhs_url=settings.xhs_mcp_url,
    )


@router.get("/api/distributions/xhs/login")
def xhs_login() -> dict:
    """按需检查登录（会短暂启动浏览器，约 20 秒）。"""
    try:
        logged_in, message = xhs.get_client().login_status()
    except xhs.XhsError as exc:
        raise HTTPException(status_code=502, detail=f"xhs {exc.reason}: {exc}") from exc
    return {"logged_in": logged_in, "message": message}


@router.get("/api/distributions/xhs/qrcode", response_model=XhsQrOut)
def xhs_qrcode() -> XhsQrOut:
    """生成扫码登录二维码（data URI）。首次启动浏览器可能 30-60 秒。"""
    try:
        result = xhs.get_client().login_qrcode()
    except xhs.XhsError as exc:
        raise HTTPException(status_code=502, detail=f"xhs {exc.reason}: {exc}") from exc
    return XhsQrOut(**result)


@router.get("/api/distributions", response_model=DistributionListOut)
def list_distributions(
    status: str | None = Query(default=None),
    target: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> DistributionListOut:
    total, rows = distribute.list_distributions(
        session, status=status, target=target, limit=limit, offset=offset
    )
    return DistributionListOut(total=total, items=[_out(session, row) for row in rows])


@router.post("/api/items/{item_id}/distribution", response_model=DistributionOut, status_code=201)
def create_distribution(
    item_id: int,
    payload: DistributionIn,
    response: Response,
    session: Session = Depends(get_session),
) -> DistributionOut:
    try:
        row = distribute.create_distribution(
            session,
            item_id,
            payload.target,
            payload.caption,
            images=payload.images,
            title=payload.title,
            publish_now=payload.publish_now,
        )
    except (LookupError, distribute.DistributionRejected, distribute.DistributionFailed,
            llm.LLMNotConfigured) as exc:
        raise _map_error(exc) from exc
    if payload.publish_now:
        response.status_code = 202
    return _out(session, row)


@router.patch("/api/distributions/{distribution_id}", response_model=DistributionOut)
def update_distribution(
    distribution_id: int,
    payload: DistributionPatch,
    session: Session = Depends(get_session),
) -> DistributionOut:
    if payload.caption is None and payload.title is None and payload.tags is None:
        raise HTTPException(status_code=422, detail="至少提供 caption / title / tags 之一")
    try:
        row = distribute.update_copy(
            session,
            distribution_id,
            caption=payload.caption,
            title=payload.title,
            tags=payload.tags,
        )
    except (LookupError, distribute.DistributionRejected) as exc:
        raise _map_error(exc) from exc
    return _out(session, row)


@router.post("/api/distributions/{distribution_id}/approve", response_model=DistributionOut)
def approve_distribution(
    distribution_id: int,
    session: Session = Depends(get_session),
) -> DistributionOut:
    try:
        row = distribute.approve(session, distribution_id)
    except (LookupError, distribute.DistributionRejected) as exc:
        raise _map_error(exc) from exc
    return _out(session, row)


@router.post("/api/distributions/{distribution_id}/publish", response_model=DistributionOut)
def publish_distribution(
    distribution_id: int,
    payload: DistributionPublishIn | None = None,
    session: Session = Depends(get_session),
) -> DistributionOut:
    body = payload or DistributionPublishIn()
    try:
        row = distribute.publish_distribution(session, distribution_id, force=body.force)
    except (LookupError, distribute.DistributionRejected, distribute.DistributionFailed) as exc:
        raise _map_error(exc) from exc
    return _out(session, row)


@router.delete("/api/distributions/{distribution_id}", status_code=204)
def delete_distribution(
    distribution_id: int,
    session: Session = Depends(get_session),
) -> None:
    try:
        distribute.delete_distribution(session, distribution_id)
    except (LookupError, distribute.DistributionRejected) as exc:
        raise _map_error(exc) from exc
