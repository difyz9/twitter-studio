"""采集：关键词搜索 / 用户时间线 / 趋势 → 规范化 → 去重入库；以及素材查询与统计。"""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from ..core.logging import get_logger
from ..core.models import Item
from ..pipeline.limits import as_utc, parse_x_time
from ..pipeline.text import normalize_text
from ..providers import opencli
from . import media_cache

log = get_logger("services.browse")


def normalize_row(row: dict, source: str) -> dict | None:
    url = str(row.get("url") or "").strip()
    body = normalize_text(str(row.get("text") or ""))
    if not url or not body:
        return None
    media = row.get("media_urls")
    urls = [u for u in media if isinstance(u, str)] if isinstance(media, list) else []
    # 视频没有图片 URL，只有 media_posters 里的封面；不存下来，瀑布流就只能显示空卡。
    posters = row.get("media_posters")
    if isinstance(posters, list):
        urls += [u for u in posters if isinstance(u, str) and u not in urls]
    return {
        "source": source,
        "source_url": url,
        "author": str(row.get("author") or "").strip().lstrip("@"),
        "body": body,
        "metrics": {
            "likes": row.get("likes", 0),
            "retweets": row.get("retweets", 0),
            "replies": row.get("replies", 0),
            "views": row.get("views", 0),
        },
        "media": urls,
        "published_at": parse_x_time(row.get("created_at")) or datetime.now(timezone.utc),
    }


def store_rows(session: Session, rows: list[dict], source: str, query: str = "") -> dict:
    """按 source_url 去重；已存在的不覆盖。query 记录素材来自哪个关键词/账号。"""
    stored: list[Item] = []
    skipped = 0
    for row in rows:
        payload = normalize_row(row, source)
        if payload is None:
            skipped += 1
            continue
        exists = session.scalar(select(Item.id).where(Item.source_url == payload["source_url"]))
        if exists:
            skipped += 1
            continue
        item = Item(**payload, query=query)
        session.add(item)
        session.flush()
        stored.append(item)
    session.commit()
    log.info("入库 source=%s query=%r stored=%d skipped=%d", source, query, len(stored), skipped)
    # 落盘放在入库之后：下载失败不能把已去重入库的素材回滚掉。
    if stored:
        for item in stored:
            try:
                media_cache.cache_item_media(item)
            except Exception as exc:  # 缓存是增强，不是采集的前置条件
                log.warning("采集素材落盘失败 item=%s: %s", item.id, exc)
        session.commit()
    return {"stored": len(stored), "skipped": skipped, "items": stored}


def browse_search(
    session: Session,
    query: str,
    limit: int,
    provider=None,
    *,
    search_query: str | None = None,
    product: str | None = None,
    exclude_replies: bool = False,
) -> dict:
    """`query` 记素材来源，`search_query` 才是发给 X 的表达式（含 min_faves/lang）。"""
    provider = provider or opencli.get_provider()
    options: dict = {}
    if product:
        options["product"] = product
    if exclude_replies:
        options["exclude_replies"] = True
    rows = provider.search(search_query or query, limit=limit, **options)
    return store_rows(session, rows, "search", query=query)


def browse_users(session: Session, users: list[str], limit: int, provider=None) -> dict:
    """逐个账号抓时间线；query 记成 `user:<账号>`，便于在页面上看出素材来源。"""
    provider = provider or opencli.get_provider()
    stored: list[Item] = []
    skipped = 0
    failed: list[str] = []
    for user in users:
        name = user.strip().lstrip("@")
        if not name:
            continue
        try:
            rows = provider.tweets(name, limit=limit)
        except opencli.OpenCLIError as exc:
            log.warning("读取 @%s 时间线失败: %s", name, exc)
            failed.append(name)
            continue
        result = store_rows(session, rows, "users", query=f"user:{name}")
        stored.extend(result["items"])
        skipped += result["skipped"]
    return {"stored": len(stored), "skipped": skipped, "items": stored, "failed": failed}


def browse_trending(session: Session, limit: int, provider=None) -> dict:
    provider = provider or opencli.get_provider()
    rows = []
    for index, row in enumerate(provider.trending(limit=limit)):
        topic = str(row.get("topic") or "").strip()
        if not topic:
            continue
        rows.append({
            "url": f"https://x.com/search?q={topic}",
            "author": "",
            "text": topic,
            "created_at": None,
            "likes": 0,
            "retweets": 0,
            "replies": 0,
            "views": row.get("rank", index + 1),
        })
    return store_rows(session, rows, "trending", query="trending")


def naive_utc(value: datetime) -> datetime:
    """SQLite 里存的是 naive UTC，比较前统一。"""
    return as_utc(value).astimezone(timezone.utc).replace(tzinfo=None)


def list_items(
    session: Session,
    *,
    limit: int = 50,
    offset: int = 0,
    q: str | None = None,
    source: str | None = None,
    status: str | None = None,
    verdict: str | None = None,
    min_quality: float | None = None,
    since: datetime | None = None,
    has_image: bool = False,
) -> tuple[int, list[Item]]:
    """返回 (过滤后总数, 当前页)。"""
    filters = []
    if q and q.strip():
        pattern = f"%{q.strip().lower()}%"
        filters.append(
            or_(func.lower(Item.body).like(pattern), func.lower(Item.author).like(pattern))
        )
    if source:
        filters.append(Item.source == source)
    if status:
        filters.append(Item.status == status)
    if verdict:
        filters.append(Item.quality_verdict == verdict)
    if min_quality is not None:
        filters.append(Item.quality_total >= min_quality)
    if since is not None:
        filters.append(Item.first_seen_at >= naive_utc(since))
    if has_image:
        # 图片和视频封面都在 pbs.twimg.com；video.twimg.com 的 mp4 不能直接渲染。
        # JSON 列按文本匹配，SQLite / Postgres 都成立，也不用按方言分支。
        filters.append(cast(Item.media, String).like("%pbs.twimg.com%"))

    total = int(session.scalar(select(func.count()).select_from(Item).where(*filters)) or 0)
    stmt = (
        select(Item)
        .where(*filters)
        .order_by(Item.first_seen_at.desc(), Item.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return total, list(session.scalars(stmt))


def get_item(session: Session, item_id: int) -> Item | None:
    return session.get(Item, item_id)


def item_stats(session: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone().date()
    today_start = datetime.combine(today, time.min).astimezone()
    week_start = today_start - timedelta(days=7)

    total = int(session.scalar(select(func.count()).select_from(Item)) or 0)
    today_count = int(
        session.scalar(
            select(func.count()).select_from(Item).where(Item.first_seen_at >= naive_utc(today_start))
        ) or 0
    )
    week_count = int(
        session.scalar(
            select(func.count()).select_from(Item).where(Item.first_seen_at >= naive_utc(week_start))
        ) or 0
    )
    by_source = {
        row[0]: int(row[1])
        for row in session.execute(select(Item.source, func.count()).group_by(Item.source)).all()
    }
    by_status = {
        row[0]: int(row[1])
        for row in session.execute(select(Item.status, func.count()).group_by(Item.status)).all()
    }
    return {
        "total": total,
        "today": today_count,
        "last_7d": week_count,
        "by_source": by_source,
        "by_status": by_status,
    }
