"""帖子格式（style）：归一化与从正文推断。纯函数，不读 DB、不调模型。

格式是增长学习的一个维度：同样的选题，二选一/干货/作品展示的涨粉效率不同。
"""

from __future__ import annotations

import re

from .text import normalize_text

STYLES = ("choice", "progress", "tip", "showcase", "other")
# 常规出稿只在这些格式里轮换；progress 由每日复盘专用
COMPOSE_STYLES = ("choice", "tip", "showcase")

_CHOICE = re.compile(r"(还是|选哪个|哪一个|你会选|二选一)")
_PROGRESS = re.compile(r"(第\s*\d+\s*天|进度条|\d+\s*→\s*\d+|曝光.{0,30}粉丝|粉丝.{0,30}曝光)")
_TIP = re.compile(r"(工作流|提示词|步骤|教程|怎么|如何|技巧|工具|方法|流程|实操)")
_SHOWCASE = re.compile(r"(画面|构图|镜头|配色|插画|作品|人设|角色设计)")


def normalize_style(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in STYLES else "other"


def infer_style(text: str) -> str:
    """从正文推断格式；匹配不到就是 other。顺序即优先级。"""
    body = normalize_text(text)
    if not body:
        return "other"
    if _PROGRESS.search(body):
        return "progress"
    if _CHOICE.search(body):
        return "choice"
    if _TIP.search(body):
        return "tip"
    if _SHOWCASE.search(body):
        return "showcase"
    return "other"
