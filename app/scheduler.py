"""APScheduler 进程内调度。默认关闭（STUDIO_SCHEDULER=0）。

五类任务与 twitter-agent-workflow 的 Hermes cron 一一对应；切换由阶段三执行，
现有 cron 在此之前保持原样。
"""

import threading
import time

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import func, select

from .core.config import PROJECT_ROOT, settings
from .core.db import SessionLocal
from .core.logging import get_logger
from .core.models import Audit, Draft, Setting
from .core.files import image_usable
from .providers import opencli
from .services import (browse, compose, engage, engage_queue, growth, measure, publish, quality,
                       report, stats, topics, watch)

log = get_logger("scheduler")

SCHEDULE_MINUTES = {
    "browse-search": 30,
    "browse-users": 120,
    "watch": 5,
    "compose": 10,
    "engage": 60,
    "publish": 10,
    "topics": 60,
    "measure": 30,
    "quality": 30,
}

_scheduler: BackgroundScheduler | None = None


def _read_list(path) -> list[str]:
    if not path.exists():
        return []
    rows = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            rows.append(line)
    return rows


def job_browse_search() -> None:
    with SessionLocal() as session:
        for keyword in _read_list(PROJECT_ROOT / "configs" / "search-keywords.txt"):
            try:
                browse.browse_search(session, keyword, 5)
            except Exception as exc:  # 单关键词失败不影响整轮
                log.warning("搜索 %s 失败: %s", keyword, exc)


def job_browse_users() -> None:
    users = [row.split()[0] for row in _read_list(PROJECT_ROOT / "configs" / "twitter-users.txt")]
    if not users:
        return
    with SessionLocal() as session:
        try:
            browse.browse_users(session, users, 5)
        except Exception as exc:
            log.warning("用户时间线采集失败: %s", exc)


def job_watch() -> None:
    """5 分钟一轮，但只跑各自到期的监听（interval_minutes 由每个关键词控制）。"""
    provider = opencli.get_provider()
    with SessionLocal() as session:
        result = watch.run_due(session, provider)
    if result["due"]:
        log.info(
            "关键词监听：到期 %d 条，入库 %d 条，跳过 %d 条，失败 %s",
            result["due"],
            result["stored"],
            result["skipped"],
            result["failed"] or "无",
        )


def job_compose() -> None:
    """挑一条还没出过稿的素材（status='new'）出草稿；没有就跳过，不调模型。"""
    if not settings.deepseek_api_key.strip():
        log.warning("未配置 DEEPSEEK_API_KEY，跳过自动出稿")
        return
    with SessionLocal() as session:
        try:
            total, items = browse.list_items(session, limit=1, status="new")
            if not items:
                log.debug("没有 status=new 的素材，跳过自动出稿")
                return
            compose.create_draft(session, items[0].id, style=growth.pick_style(session))
        except Exception as exc:
            log.warning("自动出稿失败: %s", exc)


def job_engage() -> None:
    if not settings.dry_run:
        raise engage.EngageRejected("已关闭无人值守的真实回复，请在 X 上人工回复")
    if not settings.deepseek_api_key.strip():
        log.warning("未配置 DEEPSEEK_API_KEY，跳过自动互动")
        return
    with SessionLocal() as session:
        try:
            candidates = engage.candidate_cache.get(session)
            for candidate in candidates[:1]:
                engage.reply_to(session, candidate, None, provider=opencli.OpenCLIProvider(dry_run=True))
        except Exception as exc:
            log.warning("自动互动失败: %s", exc)


def job_engage_queue() -> None:
    """把信息流候选落进互动队列。只入队，不发送；单轮失败不影响后续调度。"""
    with SessionLocal() as session:
        try:
            result = engage_queue.sync(session, limit=10, enrich=2)
        except Exception as exc:  # noqa: BLE001 - 采集失败只记日志，等下轮
            log.warning("互动入队失败：%s", exc)
            return
    log.info(
        "互动入队：抓取 %d，保留 %d，入队 %d，过期 %d",
        result["fetched"],
        result["kept"],
        result["queued"],
        result["expired"],
    )


def job_publish() -> None:
    """消费 approved 队列。

    无图草稿在**查询层**就排除，所以 batch=1 时队首的无图稿不会饿死后面的带图稿；
    候选放宽到 max(batch*5, 20)，发满 batch 为止。
    """
    with SessionLocal() as session:
        batch = max(1, settings.publish_batch_size)
        require_image = settings.live_publishing and settings.require_image

        if require_image:
            stuck = stats.approved_without_usable_image(session)
            if stuck:
                log.info(
                    "有 %s 条 approved 草稿没有配图，当前策略不会自动发布"
                    "（/api/status.approved_no_image，可在草稿页手动处理）",
                    stuck,
                )

        stmt = select(Draft).where(Draft.status == "approved")
        if require_image:
            stmt = stmt.where(Draft.image_path != "")
        drafts = list(
            session.scalars(stmt.order_by(Draft.id.asc()).limit(max(batch * 5, 20)))
        )
        if not drafts:
            log.debug("没有可发布的 approved 草稿，跳过自动发布")
            return

        published = 0
        for draft in drafts:
            if published >= batch:
                break
            if require_image and not image_usable(draft):
                # 有路径但文件不存在：置 failed，别让它永久占着队首
                draft.status = "failed"
                draft.error = "配图文件缺失，无法按当前策略发布"
                session.add(
                    Audit(
                        action="publish.skip_no_image",
                        payload={"draft_id": draft.id, "reason": "image_missing"},
                    )
                )
                session.commit()
                log.warning("跳过无图草稿 #%s（配图文件缺失，已置 failed）", draft.id)
                continue
            try:
                publish.publish_draft(session, draft.id)
                published += 1
            except publish.PublishRejected as exc:
                log.debug("自动发布暂停（草稿 #%s）：%s", draft.id, exc)
                break
            except publish.PublishFailed as exc:
                log.warning("自动发布失败（草稿 #%s）：%s", draft.id, exc)
                break


def _username() -> str:
    return settings.publish_username or ""


def _keyword_cursor(session) -> int:
    row = session.get(Setting, "topics_keyword_cursor")
    return int(row.value) if row and row.value.isdigit() else 0


def job_topics() -> None:
    """60 分钟：trending 全量 + 每轮 2 个关键词的搜索聚合。"""
    from .core.models import Setting

    provider = opencli.get_provider()
    with SessionLocal() as session:
        try:
            topics.refresh_from_trending(session, provider, limit=20)
        except opencli.OpenCLIError as exc:
            log.warning("trending 拉取失败（%s）：%s", exc.reason, exc)
            return
        keywords = topics.search_keywords()
        if keywords:
            cursor = _keyword_cursor(session)
            picked = [keywords[(cursor + offset) % len(keywords)] for offset in range(min(2, len(keywords)))]
            topics.refresh_from_search(session, provider, picked, per_keyword=10)
            row = session.get(Setting, "topics_keyword_cursor")
            value = str((cursor + 2) % len(keywords))
            if row is None:
                session.add(Setting(key="topics_keyword_cursor", value=value))
            else:
                row.value = value
            session.commit()
    log.info("话题刷新完成")


def job_report() -> None:
    """每天 21:30 生成一条复盘草稿；没有数据就跳过，不发布。"""
    with SessionLocal() as session:
        try:
            draft, stats = report.generate_daily(session)
        except report.ReportRejected as exc:
            log.info("跳过每日复盘：%s", exc)
            return
        except Exception as exc:  # noqa: BLE001 - 单日失败不影响其它任务
            log.warning("每日复盘失败：%s", exc)
            return
    log.info(
        "每日复盘草稿 #%s（%s）：发帖 %s，曝光 %s，粉丝 %s",
        draft.id, stats["date"], stats["posts"], stats["views"],
        stats.get("follower_delta"),
    )


def job_measure() -> None:
    """30 分钟：每帖指标 + 账号粉丝快照（只读）。"""
    provider = opencli.get_provider()
    with SessionLocal() as session:
        result = measure.measure_once(session, provider, _username())
    log.info("增长测量：%s", result)


def job_learn() -> None:
    with SessionLocal() as session:
        result = growth.learn(session)
    log.info("增长学习：%s", result)


def job_plan() -> None:
    with SessionLocal() as session:
        candidates = growth.plan_next(session, n=3)
    log.info("下一帖计划：%d 条候选", len(candidates))


def job_quality() -> None:
    """30 分钟：批量分析 + 对 publish 且过阈值的素材最多 refine 2 条。"""
    from sqlalchemy import select as _select

    with SessionLocal() as session:
        counts = quality.analyze_batch(session, limit=settings.analyze_batch)
        log.info("质量分析：%s", counts)
        refined = 0
        rows = session.scalars(
            _select(quality.QualityReportRow)
            .where(
                quality.QualityReportRow.verdict == "publish",
                quality.QualityReportRow.total >= settings.analyze_min_total,
            )
            .order_by(quality.QualityReportRow.total.desc())
        ).all()
        for row in rows:
            if refined >= 2:
                break
            if session.scalar(_select(Draft.id).where(Draft.item_id == row.item_id)) is not None:
                continue
            try:
                quality.refine(session, row.item_id)
                refined += 1
            except Exception as exc:  # noqa: BLE001
                log.debug("跳过加工素材 #%s：%s", row.item_id, exc)


# ── 页面手动触发：允许从页面触发的**非发布写操作** ──────────────
# 这几个会写 items / drafts（STUDIO_AUTO_APPROVE=1 时还可能写 approved），
# 但**绝不触发 publish / engage**，所以从页面点也安全。
MANUAL_SAFE_JOBS = ("browse-search", "browse-users", "watch", "compose")
_job_locks = {name: threading.Lock() for name in MANUAL_SAFE_JOBS}


class JobUnknown(RuntimeError):
    """不在白名单里的任务。路由映射 400。"""


class JobBusy(RuntimeError):
    """同名任务已在跑。路由映射 409。"""


def _search_keywords() -> list[str]:
    return _read_list(PROJECT_ROOT / "configs" / "search-keywords.txt")


def _watched_users() -> list[str]:
    return [row.split()[0] for row in _read_list(PROJECT_ROOT / "configs" / "twitter-users.txt")]


def _run_browse_search_once() -> dict:
    stored = skipped = 0
    with SessionLocal() as session:
        for keyword in _search_keywords():
            result = browse.browse_search(session, keyword, 5)
            stored += result["stored"]
            skipped += result["skipped"]
    return {"stored": stored, "skipped": skipped}


def _run_browse_users_once() -> dict:
    users = _watched_users()
    if not users:
        return {"stored": 0, "skipped": 0}
    with SessionLocal() as session:
        result = browse.browse_users(session, users, 5)
    return {"stored": result["stored"], "skipped": result["skipped"]}


def _run_watch_once() -> dict:
    """页面手动触发：无视 interval，跑一遍所有启用的监听。"""
    provider = opencli.get_provider()
    stored = skipped = 0
    with SessionLocal() as session:
        for row in watch.list_watches(session):
            if not row.enabled:
                continue
            try:
                result = watch.run_watch(session, row, provider=provider)
            except Exception as exc:  # noqa: BLE001 - 单条失败继续
                log.warning("手动监听 %r 失败：%s", row.query, exc)
                continue
            stored += result["stored"]
            skipped += result["skipped"]
    return {"stored": stored, "skipped": skipped}


def _run_compose_once() -> dict:
    job_compose()
    return {"stored": 0, "skipped": 0}


_MANUAL_HANDLERS = {
    "browse-search": _run_browse_search_once,
    "browse-users": _run_browse_users_once,
    "watch": _run_watch_once,
    "compose": _run_compose_once,
}


def run_manual_job(job_id: str) -> dict:
    """给 POST /api/jobs/{job_id}/run 用：MANUAL_SAFE_JOBS 硬白名单 + 同名任务不排队。

    白名单只含非发布写操作；publish / engage 永远不在此列。
    """
    if job_id not in MANUAL_SAFE_JOBS or job_id not in _MANUAL_HANDLERS:
        raise JobUnknown(job_id)
    lock = _job_locks[job_id]
    if not lock.acquire(blocking=False):
        raise JobBusy(job_id)
    started = time.monotonic()
    try:
        detail = _MANUAL_HANDLERS[job_id]()
    finally:
        lock.release()
    return {
        "job": job_id,
        "ok": True,
        "stored": detail.get("stored", 0),
        "skipped": detail.get("skipped", 0),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def build_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=settings.timezone)
    scheduler.add_job(job_browse_search, IntervalTrigger(minutes=SCHEDULE_MINUTES["browse-search"]),
                      id="browse-search", name="关键词搜索", max_instances=1, coalesce=True)
    scheduler.add_job(job_browse_users, IntervalTrigger(minutes=SCHEDULE_MINUTES["browse-users"]),
                      id="browse-users", name="用户时间线", max_instances=1, coalesce=True)
    scheduler.add_job(job_watch, IntervalTrigger(minutes=SCHEDULE_MINUTES["watch"]),
                      id="watch", name="关键词监听", max_instances=1, coalesce=True)
    scheduler.add_job(job_compose, IntervalTrigger(minutes=SCHEDULE_MINUTES["compose"]),
                      id="compose", name="选题出稿", max_instances=1, coalesce=True)
    if settings.dry_run:
        scheduler.add_job(job_engage, IntervalTrigger(minutes=SCHEDULE_MINUTES["engage"]),
                          id="engage", name="互动演练", max_instances=1, coalesce=True)
    scheduler.add_job(job_publish, IntervalTrigger(minutes=SCHEDULE_MINUTES["publish"]),
                      id="publish", name="自动发布", max_instances=1, coalesce=True)
    scheduler.add_job(job_topics, IntervalTrigger(minutes=SCHEDULE_MINUTES["topics"]),
                      id="topics", name="话题发现", max_instances=1, coalesce=True)
    scheduler.add_job(job_measure, IntervalTrigger(minutes=SCHEDULE_MINUTES["measure"]),
                      id="measure", name="增长测量", max_instances=1, coalesce=True)
    if settings.report_enabled:
        scheduler.add_job(job_report, CronTrigger(hour=21, minute=30),
                          id="report", name="每日复盘", max_instances=1, coalesce=True)
    scheduler.add_job(job_quality, IntervalTrigger(minutes=SCHEDULE_MINUTES["quality"]),
                      id="quality", name="质量分析", max_instances=1, coalesce=True)
    queue_minutes = max(0, int(settings.engage_queue_minutes))
    if queue_minutes > 0:
        scheduler.add_job(job_engage_queue, IntervalTrigger(minutes=queue_minutes),
                          id="engage-queue", name="互动入队", max_instances=1, coalesce=True)
    scheduler.add_job(job_learn, CronTrigger(hour=3, minute=0),
                      id="learn", name="增长学习", max_instances=1, coalesce=True)
    scheduler.add_job(job_plan, CronTrigger(hour=4, minute=0),
                      id="plan", name="下一帖计划", max_instances=1, coalesce=True)
    return scheduler


def start() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = build_scheduler()
    _scheduler.start()
    log.info("调度已启动：%s", ", ".join(job.id for job in _scheduler.get_jobs()))


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log.info("调度已停止")


def jobs_snapshot() -> dict:
    if _scheduler is None:
        return {
            "enabled": False,
            "jobs": [
                {"id": job_id, "name": name, "next_run_time": None}
                for job_id, name in (
                    ("browse-search", "关键词搜索"),
                    ("browse-users", "用户时间线"),
                    ("watch", "关键词监听"),
                    ("compose", "选题出稿"),
                    ("engage", "互动演练"),
                    ("publish", "自动发布"),
                    ("topics", "话题发现"),
                    ("measure", "增长测量"),
                    ("quality", "质量分析"),
                    ("engage-queue", "互动入队"),
                    ("report", "每日复盘"),
                    ("learn", "增长学习"),
                    ("plan", "下一帖计划"),
                )
            ],
        }
    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "name": job.name,
            "next_run_time": job.next_run_time,
        })
    return {"enabled": True, "jobs": jobs}
