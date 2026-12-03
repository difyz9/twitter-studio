"""QQ 频道分发：包装 tencent-channel-cli。

CLI 需要单独安装并扫码登录，`qq_guild_id` / `qq_channel_id` 都配置后才算可用。
不在这里处理 dry-run 或审核，由 services.distribute 决定。
"""

from __future__ import annotations

import json
import shutil
import subprocess

from ..core.config import settings
from ..core.logging import get_logger

log = get_logger("providers.qq")


class QQError(RuntimeError):
    pass


class QQClient:
    @property
    def binary(self) -> str:
        return settings.qq_bin.strip()

    @property
    def configured(self) -> bool:
        return bool(
            settings.qq_guild_id.strip()
            and settings.qq_channel_id.strip()
            and self.binary
            and shutil.which(self.binary)
        )

    @property
    def missing(self) -> str:
        if not settings.qq_guild_id.strip() or not settings.qq_channel_id.strip():
            return "未配置 STUDIO_QQ_GUILD_ID / STUDIO_QQ_CHANNEL_ID"
        if not self.binary or not shutil.which(self.binary):
            return f"找不到 {self.binary or 'tencent-channel-cli'}，先 npm i -g tencent-channel-cli 并登录"
        return ""

    def publish(self, caption: str, images: list[str]) -> dict:
        if not self.configured:
            raise QQError(self.missing or "QQ 频道未配置")
        if not images:
            raise QQError("没有可发布的图片")
        argv = [
            self.binary,
            "feed",
            "publish-feed",
            "--guild-id",
            settings.qq_guild_id.strip(),
            "--channel-id",
            settings.qq_channel_id.strip(),
            "--content",
            caption,
        ]
        for image in images:
            argv += ["--image", image]
        argv.append("--json")
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=settings.qq_publish_timeout,
            )
        except FileNotFoundError as exc:
            raise QQError(f"找不到 {self.binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise QQError(f"QQ 频道发布超时（{settings.qq_publish_timeout}s）") from exc
        except OSError as exc:
            raise QQError(f"QQ 频道发布无法执行: {exc}") from exc

        stdout = (proc.stdout or "").strip()
        try:
            payload = json.loads(stdout) if stdout else {}
        except ValueError as exc:
            raise QQError(f"QQ 频道返回非 JSON: {(stdout or proc.stderr)[:300]}") from exc
        if proc.returncode != 0:
            raise QQError(f"QQ 频道退出码 {proc.returncode}: {(proc.stderr or stdout)[:300]}")
        if not isinstance(payload, dict) or not payload.get("success"):
            detail = payload.get("data", {}).get("retMsg") if isinstance(payload, dict) else ""
            raise QQError(f"QQ 频道发布失败: {detail or stdout[:300]}")
        return payload


_client: QQClient | None = None


def get_client() -> QQClient:
    global _client
    if _client is None:
        _client = QQClient()
    return _client


def reset_client() -> None:
    global _client
    _client = None
