"""话题 → 内容桶的规则表（纯规则，不调模型）。"""

BUCKETS = ("AI 工具", "二次元", "职场效率", "生活", "泛科技", "其他")

_RULES: dict[str, tuple[str, ...]] = {
    "AI 工具": (
        "ai", "gpt", "prompt", "提示词", "agent", "llm", "模型", "midjourney",
        "stable diffusion", "图像生成", "ai绘画", "aiイラスト",
    ),
    "二次元": (
        "anime", "动漫", "二次元", "插画", "イラスト", "manga", "漫画", "cosplay",
        "game", "游戏", "vtub", "galgame", "声优",
    ),
    "职场效率": (
        "效率", "productivity", "工作", "简历", "excel", "notion", "副业", "remote",
        "职场", "升职", "面试",
    ),
    "生活": (
        "生活", "美食", "旅行", "穿搭", "健身", "读书", "咖啡", "猫", "宠物", "心情",
    ),
    "泛科技": (
        "科技", "iphone", "apple", "硬件", "开源", "python", "devops", "云", "芯片", "手机",
    ),
}

# trending 的 category 形如「中国 的趋势」，只能当弱提示
_CATEGORY_HINTS: dict[str, str] = {
    "科技": "泛科技",
    "技术": "泛科技",
    "动漫": "二次元",
    "游戏": "二次元",
    "娱乐": "二次元",
    "商业": "职场效率",
    "职场": "职场效率",
    "生活": "生活",
}


def bucket_for(text: str, category: str = "") -> str:
    """先按规则表匹配正文，再退回 category 提示，最后「其他」。"""
    lowered = str(text or "").lower()
    best, best_len = "其他", 0
    for bucket, keywords in _RULES.items():
        for keyword in keywords:
            if keyword in lowered and len(keyword) > best_len:
                best, best_len = bucket, len(keyword)
    if best != "其他":
        return best
    for hint, bucket in _CATEGORY_HINTS.items():
        if hint in str(category or ""):
            return bucket
    return "其他"
