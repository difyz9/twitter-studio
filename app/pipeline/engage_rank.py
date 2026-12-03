"""互动候选打分：纯函数，不读 DB、不发网络、不读时钟（`now` 由调用方传入）。

输入是 feed 归一化后的帖子 dict（`created_at` 已解析成 datetime），输出分数与
人类可读的理由。硬过滤（转推/自己/过期/过热/黑名单）在这里一次判定，服务层只负责
计数，避免两处口径漂移。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from math import log1p
from typing import Sequence

from .limits import as_utc
from .text import has_hook, normalize_text

# 进入候选队列 / 可自动发送的建议阈值
SUGGEST_MIN = 40.0
AUTO_MIN = 60.0

# 每个来源的时效窗口（分钟）。for-you 会翻出旧帖，所以放宽；following 追首评，收紧。
SOURCE_WINDOWS = {
    "following": 60,
    "for-you": 180,
    "list": 120,
    "keyword": 60,
    "mention": 90,
}

# 大热帖里回复等于不存在：超过这条线直接出局
MAX_LIKES = 2000
MAX_REPLIES = 80
MIN_CHARS = 15

# 互关/抽奖/转发诱导：回复这类帖子没有对话价值，还会拉低账号权重
BAIT_TERMS = (
    "抽奖", "点赞转发", "转发此帖", "关注并转发", "转发抽", "评论区抽",
    "giveaway", "like & rt", "like and retweet", "follow + rt", "tag a friend",
)

WEIGHTS = {
    "velocity": 30.0,
    "sweet": 25.0,
    "fresh": 20.0,
    "relevance": 15.0,
    "conversation": 10.0,
}

_NUMBER = re.compile(r"^([\d.]+)\s*([kKmM]?)$")


@dataclass(frozen=True)
class Ranked:
    score: float
    reason: str
    age_minutes: int


def as_int(value: object) -> int:
    """X 的计数可能是 int、"4200" 或 "1.2K"。解析失败按 0。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = _NUMBER.match(str(value or "").strip().replace(",", ""))
    if not match:
        return 0
    number = float(match.group(1))
    unit = match.group(2).lower()
    if unit == "k":
        number *= 1_000
    elif unit == "m":
        number *= 1_000_000
    return max(0, int(number))


def window_for(source: str, override: int | None = None) -> int:
    if override is not None and override > 0:
        return int(override)
    return SOURCE_WINDOWS.get(source, 90)


def is_original(row: dict) -> bool:
    text = str(row.get("text") or "")
    return not row.get("is_retweet") and not text.lstrip().startswith("RT @")


def engagement_total(metrics: dict) -> int:
    likes = as_int(metrics.get("likes"))
    replies = as_int(metrics.get("replies"))
    retweets = as_int(metrics.get("retweets"))
    bookmarks = as_int(metrics.get("bookmarks"))
    return likes + 2 * replies + 3 * retweets + bookmarks


def _sweet_spot(likes: int, replies: int) -> float:
    """20–800 赞、回复不超过 30 是「你的回复还能被看到」的区间。"""
    if likes <= 5:
        base = 0.25
    elif likes < 20:
        base = 0.25 + 0.75 * (likes - 5) / 15
    elif likes <= 800:
        base = 1.0
    elif likes <= 2000:
        base = 1.0 - 0.7 * (likes - 800) / 1200
    else:
        base = 0.1
    if replies <= 30:
        penalty = 1.0
    elif replies <= MAX_REPLIES:
        penalty = 1.0 - 0.6 * (replies - 30) / (MAX_REPLIES - 30)
    else:
        penalty = 0.0
    return max(0.0, min(1.0, base * penalty))


def _relevance(text: str, keywords: Sequence[str], followed: bool) -> tuple[float, str]:
    lowered = text.lower()
    hit = next((keyword for keyword in keywords if keyword.lower() in lowered), "")
    topic = 1.0 if hit else (0.6 if followed else 0.0)
    hook = 1.0 if has_hook(text) else 0.0
    return 0.5 * hook + 0.5 * topic, hit


def _conversation_open(replies: int) -> float:
    if replies == 0:
        return 0.7
    if replies <= 30:
        return 1.0
    if replies <= MAX_REPLIES:
        return 0.6
    return 0.0


def filter_reason(
    row: dict,
    *,
    now: datetime,
    source: str,
    blocked: Sequence[str] = (),
    self_username: str = "",
    window_minutes: int | None = None,
) -> str:
    """返回出局原因；空串表示保留。顺序即优先级，便于日志归因。"""
    text = normalize_text(str(row.get("text") or ""))
    if not row.get("tweet_id") and not row.get("url"):
        return "no_id"
    if not is_original(row):
        return "retweet"
    author = str(row.get("author") or "").strip().lstrip("@").lower()
    if self_username and author == self_username.strip().lstrip("@").lower():
        return "self"
    if len(text) < MIN_CHARS:
        return "too_short"
    created = row.get("created_at")
    if not isinstance(created, datetime):
        return "no_time"
    window = window_for(source, window_minutes)
    age = (as_utc(now) - as_utc(created)).total_seconds() / 60
    if age > window:
        return "too_old"
    metrics = row.get("metrics") or {}
    if as_int(metrics.get("likes")) > MAX_LIKES or as_int(metrics.get("replies")) > MAX_REPLIES:
        return "too_hot"
    # 短正文 + 链接卡片 = 新闻标题/转发式内容，不是能对话的帖
    if row.get("card") and len(text) < 80:
        return "has_card"
    lowered = text.lower()
    if any(term in lowered for term in BAIT_TERMS):
        return "bait"
    if any(term and term.lower() in lowered for term in blocked):
        return "blocked"
    return ""


def evaluate(
    row: dict,
    *,
    now: datetime,
    source: str,
    keywords: Sequence[str] = (),
    blocked: Sequence[str] = (),
    self_username: str = "",
    author_followed: bool = False,
    window_minutes: int | None = None,
) -> tuple[Ranked | None, str]:
    """返回 (打分结果, 出局原因)。出局时第二项非空，结果项为 None。"""
    reason = filter_reason(
        row,
        now=now,
        source=source,
        blocked=blocked,
        self_username=self_username,
        window_minutes=window_minutes,
    )
    if reason:
        return None, reason

    text = normalize_text(str(row.get("text") or ""))
    metrics = row.get("metrics") or {}
    likes = as_int(metrics.get("likes"))
    replies = as_int(metrics.get("replies"))
    created = row["created_at"]
    age = max(0, int((as_utc(now) - as_utc(created)).total_seconds() // 60))
    window = window_for(source, window_minutes)

    per_minute = engagement_total(metrics) / max(age, 1)
    velocity = min(1.0, log1p(per_minute) / log1p(4.0))
    sweet = _sweet_spot(likes, replies)
    fresh = max(0.0, min(1.0, 1.0 - age / window))
    relevance, keyword = _relevance(text, keywords, author_followed)
    conversation = _conversation_open(replies)

    score = round(
        WEIGHTS["velocity"] * velocity
        + WEIGHTS["sweet"] * sweet
        + WEIGHTS["fresh"] * fresh
        + WEIGHTS["relevance"] * relevance
        + WEIGHTS["conversation"] * conversation,
        1,
    )

    bits = [
        f"{age} 分钟前",
        f"{likes} 赞 / {replies} 回复",
        f"速度 {per_minute:.1f}/分",
    ]
    if keyword:
        bits.append(f"命中「{keyword}」")
    elif author_followed:
        bits.append("你关注的人")
    if has_hook(text):
        bits.append("有钩子")
    return Ranked(score=score, reason=" · ".join(bits), age_minutes=age), ""
