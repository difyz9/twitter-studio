"""命令行入口：`python -m app.cli run search|users|watch|topics|measure|compose|publish|engage|learn|plan|all [--once] [--live]`。

复用 scheduler 里的 job 函数，一行 JSON 摘要打到 stdout，便于 cron 日志收集。
成功 exit 0；任一 job 抛异常 exit 1。

`publish` / `engage` 是写任务：**默认强制 dry-run**，只有显式 `--live` 才对外发；
`run all` 默认只跑只读采集/分析任务（含 watch），`run all --live` 才追加 publish。
"""

import argparse
import json
import sys
import time
from typing import Callable

from .core.config import settings
from .core.db import init_db
from .scheduler import (
    job_browse_search,
    job_browse_users,
    job_compose,
    job_engage,
    job_engage_queue,
    job_learn,
    job_measure,
    job_plan,
    job_publish,
    job_quality,
    job_report,
    job_topics,
    job_watch,
)

def job_cache_media() -> dict:
    """给历史素材补本地图片副本（按日期落到 media/collected/）。"""
    from .core.db import SessionLocal
    from .services.media_cache import backfill

    with SessionLocal() as session:
        return backfill(session)


JOBS: dict[str, tuple[str, Callable[[], dict | None]]] = {
    "search": ("关键词搜索", job_browse_search),
    "users": ("用户时间线", job_browse_users),
    "watch": ("关键词监听", job_watch),
    "compose": ("选题出稿", job_compose),
    "publish": ("自动发布", job_publish),
    "engage": ("互动演练", job_engage),
    "engage-queue": ("互动入队", job_engage_queue),
    "quality": ("质量分析", job_quality),
    "report": ("每日复盘", job_report),
    "topics": ("话题发现", job_topics),
    "measure": ("增长测量", job_measure),
    "learn": ("增长学习", job_learn),
    "plan": ("下一帖计划", job_plan),
    "cache-media": ("采集素材落盘", job_cache_media),
}

WRITE_JOBS = {"publish", "engage"}
# 增长相关只读任务排在 compose 之前：先有话题/测量，再出稿
READ_ONLY_ALL = ["search", "users", "watch", "topics", "measure", "quality", "compose"]


def job_names(job: str, live: bool) -> list[str]:
    if job != "all":
        return [job]
    return [*READ_ONLY_ALL, *(["publish"] if live else [])]


def run_job(name: str, live: bool = False) -> dict:
    label, job = JOBS[name]
    forced = name in WRITE_JOBS and not live
    previous_dry_run = settings.dry_run
    if forced:
        settings.dry_run = True
    started = time.monotonic()
    try:
        if name == "engage" and live:
            raise ValueError("互动任务仅支持 dry-run，请移除 --live")
        detail = job() or {}
    except Exception as exc:  # 任一 job 失败都要能让 cron 看见
        return {
            "job": name,
            "ok": False,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "dry_run_forced": forced,
            "detail": {"name": label, "error": str(exc)[:300]},
        }
    finally:
        settings.dry_run = previous_dry_run
    return {
        "job": name,
        "ok": True,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "dry_run_forced": forced,
        "detail": {"name": label, **detail},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="twitter-studio 任务运行器（与进程内调度共用同一批 job 函数）",
        epilog=(
            "任务名：search / users / compose / publish / engage / engage-queue / report / "
            "cache-media / all；publish 默认 dry-run；engage 仅支持 dry-run"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="执行一次任务")
    run.add_argument(
        "job",
        choices=[*JOBS.keys(), "all"],
        help="任务名：search / users / compose / publish / engage / cache-media / all",
    )
    run.add_argument("--once", action="store_true", help="只跑一次后退出（本来就是一次）")
    run.add_argument(
        "--live",
        action="store_true",
        help="publish 默认 dry-run，此参数可允许真实发布（仍需 STUDIO_DRY_RUN=0）；不适用于 engage",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # cron 可能在没有任何服务进程的情况下单独调用：先保证表存在。
    init_db()
    ok = True
    for name in job_names(args.job, args.live):
        result = run_job(name, live=args.live)
        ok = ok and bool(result["ok"])
        print(json.dumps(result, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
