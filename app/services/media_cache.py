"""采集素材落盘：把 pbs.twimg.com 图片存到 media/collected/<日期>/。

页面展示优先用本地副本（/media/... 静态目录），远端 URL 仍留在 `item.media` 里：
分发链路要按 pbs 白名单重新校验，`has_image` 过滤也按它匹配，两套口径不混用。

存储按内容哈希命名（跨素材天然去重），失败只记日志不阻断采集——采集的价值是
拿到素材本身，不是把每张图都下全。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import String, cast, select

from ..core.config import settings
from ..core.logging import get_logger
from ..core.models import Item
from ..providers import media

log = get_logger("services.media_cache")

# 一条素材最多落盘几张：卡片只显示首图，X 分发上限 4；再多只留在远端。
MAX_CACHED = 4


def local_url(path: Path) -> str:
    """绝对路径 → `/media/...` 静态 URL（与 routes_distribute 同一口径）。"""
    return f"/media/{path.relative_to(settings.media_dir).as_posix()}"


def cache_item_media(item: Item, *, force: bool = False) -> list[str]:
    """下载 item.media 里的 pbs 图片并写回 item.media_local。

    `force=False` 时已有本地副本直接返回，避免重复抓取。返回 `/media/...` 列表。
    """
    existing = [url for url in (item.media_local or []) if isinstance(url, str)]
    if existing and not force:
        return existing
    if not settings.cache_media:
        return existing

    folder = settings.media_dir / "collected" / datetime.now().strftime("%Y-%m-%d")
    cached: list[str] = []
    for url in item.media or []:
        if len(cached) >= MAX_CACHED:
            break
        if not isinstance(url, str) or not media.is_image_url(url):
            continue
        try:
            path, _digest = media.download_image(url, folder, timeout=15)
        except media.MediaError as exc:
            log.warning("采集素材落盘失败 item=%s url=%s: %s", item.id, url[:120], exc)
            continue
        value = local_url(path)
        if value not in cached:
            cached.append(value)
    item.media_local = cached
    return cached


def backfill(session, *, limit: int | None = None, force: bool = False) -> dict:
    """给历史素材补本地副本。只处理有 pbs 图片且 media_local 为空的记录。"""
    stmt = (
        select(Item)
        .where(cast(Item.media, String).like("%pbs.twimg.com%"))
        .order_by(Item.id.desc())
    )
    if limit:
        stmt = stmt.limit(limit)
    items: int = 0
    images: int = 0
    for item in session.scalars(stmt):
        if not force and (item.media_local or []):
            continue
        try:
            cached = cache_item_media(item, force=force)
        except Exception as exc:  # 单条失败不打断整批
            log.warning("补缓存失败 item=%s: %s", item.id, exc)
            continue
        if cached:
            items += 1
            images += len(cached)
            session.commit()
    return {"items": items, "images": images}
