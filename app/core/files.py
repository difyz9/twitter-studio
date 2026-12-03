"""文件层小工具（最底层，谁都可以 import）。

放在 core 而不是 pipeline/services：models 也要用，而 core 是依赖图的最底层，
`core → pipeline → services → api` 的方向不能倒着走。
"""

from pathlib import Path


def image_usable(draft) -> bool:
    """配图是否可用：有 image_path 且文件真的在。

    纯函数，被 core.models、services.publish、services.stats、scheduler 共用，
    是「无图」判断的唯一口径（横幅统计、队列筛选、发布门都走它）。
    """
    path = getattr(draft, "image_path", "") or ""
    return bool(path) and Path(path).exists()
