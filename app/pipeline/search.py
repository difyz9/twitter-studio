"""关键词监听的纯规则：搜索表达式与到期判断。

不联网、不读 DB、不读时钟；`now` 由调用方传入，便于测试跨窗口边界。
X 搜索操作符由 opencli 原样透传，这里只负责拼装。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .limits import as_utc


def build_query(query: str, *, min_faves: int = 0, lang: str = "") -> str:
    """关键词 + 最低点赞 + 语言 → X 搜索表达式。

    例：`"AI video"` + min_faves=50 + lang="en" → `"AI video" min_faves:50 lang:en`。
    """
    parts = [query.strip()]
    if min_faves > 0:
        parts.append(f"min_faves:{int(min_faves)}")
    language = lang.strip()
    if language:
        parts.append(f"lang:{language}")
    return " ".join(part for part in parts if part)


def is_due(now: datetime, last_run_at: datetime | None, interval_minutes: int) -> bool:
    """从没跑过 → 到期；否则按 UTC 比较间隔。"""
    if last_run_at is None:
        return True
    gap = max(1, int(interval_minutes))
    return as_utc(now) - as_utc(last_run_at) >= timedelta(minutes=gap)
