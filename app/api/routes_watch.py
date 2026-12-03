"""关键词监听路由：CRUD + 立即执行一轮。参数校验交给 schema。"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..core.db import get_session
from ..core.schemas import WatchIn, WatchListOut, WatchOut, WatchPatch, WatchRunOut
from ..providers.opencli import OpenCLIError
from ..services import watch

router = APIRouter(tags=["watch"])


@router.get("/api/watches", response_model=WatchListOut)
def list_watches(session: Session = Depends(get_session)) -> WatchListOut:
    rows = watch.list_watches(session)
    return WatchListOut(total=len(rows), items=[WatchOut.model_validate(row) for row in rows])


@router.post("/api/watches", response_model=WatchOut, status_code=201)
def create_watch(payload: WatchIn, session: Session = Depends(get_session)) -> WatchOut:
    try:
        row = watch.create_watch(session, **payload.model_dump())
    except watch.WatchRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return WatchOut.model_validate(row)


@router.patch("/api/watches/{watch_id}", response_model=WatchOut)
def update_watch(
    watch_id: int,
    payload: WatchPatch,
    session: Session = Depends(get_session),
) -> WatchOut:
    try:
        row = watch.update_watch(session, watch_id, payload.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except watch.WatchRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return WatchOut.model_validate(row)


@router.delete("/api/watches/{watch_id}", status_code=204)
def delete_watch(watch_id: int, session: Session = Depends(get_session)) -> None:
    try:
        watch.delete_watch(session, watch_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/watches/{watch_id}/run", response_model=WatchRunOut)
def run_watch(watch_id: int, session: Session = Depends(get_session)) -> WatchRunOut:
    try:
        row = watch.get_watch(session, watch_id)
        result = watch.run_watch(session, row)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OpenCLIError as exc:
        raise HTTPException(status_code=502, detail=f"opencli {exc.reason}: {exc}") from exc
    return WatchRunOut(watch_id=watch_id, **result)
