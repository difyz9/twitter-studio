"""opencli 的唯一出口。

其它模块一律不许直接 subprocess。失败各有可区分的 reason：
`not_found` / `timeout` / `nonzero` / `bad_json` / `x_access`。

写操作在 dry-run 下不启动子进程，直接返回 `{"dry_run": true, ...}`。
"""

import json
import re
import subprocess
from typing import Any

from ..core.config import settings
from ..core.logging import get_logger
from .x_access import XAccessError, x_request

log = get_logger("providers.opencli")


class OpenCLIError(RuntimeError):
    reason = "nonzero"

    def __init__(self, reason: str, message: str, detail: str = ""):
        super().__init__(message)
        self.reason = reason
        self.detail = detail

    @property
    def rate_limited(self) -> bool:
        return self.reason == "nonzero" and bool(re.search(r"\bHTTP\s+429\b", self.detail, re.I))


class OpenCLIProvider:
    def __init__(
        self,
        binary: str | None = None,
        profile: str | None = None,
        dry_run: bool | None = None,
        read_timeout: float | None = None,
        write_timeout: float | None = None,
    ):
        self.binary = binary if binary is not None else settings.opencli_bin
        self.profile = profile if profile is not None else settings.opencli_profile
        self.dry_run = settings.dry_run if dry_run is None else dry_run
        self.read_timeout = read_timeout or settings.opencli_read_timeout
        self.write_timeout = write_timeout or settings.opencli_write_timeout

    # ── 内部 ────────────────────────────────────────────────
    def _argv(self, command: str, args: list[str]) -> list[str]:
        argv = [self.binary]
        if self.profile.strip():
            argv += ["--profile", self.profile.strip()]
        argv += ["twitter", command, *args, "-f", "json"]
        return argv

    def _run(self, command: str, args: list[str], timeout: float) -> Any:
        argv = self._argv(command, args)
        try:
            with x_request(timeout):
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except XAccessError as exc:
            raise OpenCLIError("x_access", str(exc)) from exc
        except FileNotFoundError as exc:
            raise OpenCLIError("not_found", f"找不到 opencli 可执行文件: {self.binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise OpenCLIError("timeout", f"opencli {command} 超时（{timeout}s）") from exc
        except OSError as exc:
            raise OpenCLIError("nonzero", f"opencli 无法执行: {exc}") from exc

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        if proc.returncode != 0:
            raise OpenCLIError(
                "nonzero",
                f"opencli {command} 退出码 {proc.returncode}",
                detail=stderr or stdout[:500],
            )
        try:
            payload = json.loads(stdout)
        except (json.JSONDecodeError, ValueError) as exc:
            raise OpenCLIError(
                "bad_json",
                f"opencli {command} 返回的不是合法 JSON",
                detail=stderr or stdout[:500],
            ) from exc

        if isinstance(payload, dict):
            if payload.get("ok") is False:
                error = payload.get("error") or {}
                if isinstance(error, dict):
                    parts = [str(error.get("code") or ""), str(error.get("message") or "")]
                    hint = error.get("hint")
                    if hint:
                        parts.append(f"hint: {hint}")
                    detail = " | ".join(part for part in parts if part)
                else:
                    detail = str(error)
                raise OpenCLIError("nonzero", f"opencli {command} 返回失败", detail=detail[:600])
            return payload.get("data")
        return payload

    # ── 读 ──────────────────────────────────────────────────
    def search(
        self,
        query: str,
        limit: int = 10,
        *,
        product: str | None = None,
        exclude_replies: bool = False,
    ) -> list[dict]:
        """`product` 对应 X 的搜索 tab（top/live），由 opencli 映射成 f= 参数。"""
        args = [query, "--limit", str(limit)]
        if product:
            if product not in ("top", "live"):
                raise ValueError(f"product 必须是 top 或 live: {product}")
            args += ["--product", product]
        if exclude_replies:
            args += ["--exclude", "replies"]
        return self._rows("search", args)

    def tweets(self, user: str, limit: int = 10) -> list[dict]:
        return self._rows("tweets", [user, "--limit", str(limit)])

    def trending(self, limit: int = 20) -> list[dict]:
        return self._rows("trending", ["--limit", str(limit)])

    def profile(self, username: str) -> dict:
        """账号资料（只读）：粉丝数是真能拿到的，别用互动数倒推。"""
        data = self._run("profile", [username], self.read_timeout)
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict):
            raise OpenCLIError("bad_json", "opencli profile 返回结构不是对象")
        return data

    def notifications(self, limit: int = 40) -> list[dict]:
        return self._rows("notifications", ["--limit", str(limit)])

    def timeline(self, *, type: str = "for-you", limit: int = 20) -> list[dict]:
        """首页信息流：for-you（算法）或 following（关注的时间序）。"""
        if type not in ("for-you", "following"):
            raise ValueError(f"timeline type 必须是 for-you 或 following: {type}")
        return self._rows("timeline", ["--type", type, "--limit", str(limit)])

    def list_tweets(self, list_id: str, *, limit: int = 30) -> list[dict]:
        return self._rows("list-tweets", [str(list_id), "--limit", str(limit)])

    def lists(self, *, limit: int = 50) -> list[dict]:
        return self._rows("lists", ["--limit", str(limit)])

    def thread(self, tweet_id: str, *, limit: int = 10) -> list[dict]:
        return self._rows("thread", [str(tweet_id), "--limit", str(limit)])

    def _rows(self, command: str, args: list[str]) -> list[dict]:
        data = self._run(command, args, self.read_timeout)
        if data is None:
            return []
        if not isinstance(data, list):
            raise OpenCLIError("bad_json", f"opencli {command} 返回结构不是列表")
        return [row for row in data if isinstance(row, dict)]

    # ── 写 ──────────────────────────────────────────────────
    def post(self, text: str, images: list[str] | None = None) -> dict:
        if self.dry_run:
            log.info("dry-run：跳过 opencli post")
            return {"dry_run": True, "text": text, "images": images or []}
        args = [text]
        if images:
            args += ["--images", ",".join(images)]
        return self._write("post", args)

    def reply(self, url: str, text: str) -> dict:
        if self.dry_run:
            log.info("dry-run：跳过 opencli reply")
            return {"dry_run": True, "url": url, "text": text}
        return self._write("reply", [url, text])

    def _write(self, command: str, args: list[str]) -> dict:
        data = self._run(command, args, self.write_timeout)
        rows = data if isinstance(data, list) else [data]
        first = rows[0] if rows and isinstance(rows[0], dict) else {}
        if first.get("status") != "success":
            raise OpenCLIError(
                "nonzero",
                f"opencli {command} 未返回成功状态",
                detail=json.dumps(data, ensure_ascii=False)[:500],
            )
        return first


_provider: OpenCLIProvider | None = None


def get_provider() -> OpenCLIProvider:
    global _provider
    if _provider is None:
        _provider = OpenCLIProvider()
    return _provider


def reset_provider() -> None:
    """测试或改配置后重建。"""
    global _provider
    _provider = None
