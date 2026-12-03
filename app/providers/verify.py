"""发布后可见性核对：X 官方 oembed，不依赖 opencli、不依赖登录态。

`verify(url)` → (visible, reason)：
- 200 → (True, "visible")
- 404 → 重试 attempts 次后 (False, "not_found")
- 超时 / 网络错误 / 其它状态码 → (None, "timeout" | "http_error" | "http_<code>")
  None 表示「没查清」，调用方按不可见处理但能区分原因。
"""

import time

import httpx

from ..core.logging import get_logger
from .x_access import XAccessError, x_request

log = get_logger("providers.verify")

OEMBED_ENDPOINT = "https://publish.twitter.com/oembed"


class TweetVerifier:
    def __init__(self, timeout: float = 10.0, attempts: int = 3, delay: float = 2.0,
                 endpoint: str = OEMBED_ENDPOINT):
        self.timeout = timeout
        self.attempts = max(1, attempts)
        self.delay = delay
        self.endpoint = endpoint

    def verify(self, url: str) -> tuple[bool | None, str]:
        if not url:
            return None, "no_url"
        reason = "unknown"
        for attempt in range(1, self.attempts + 1):
            try:
                with x_request(self.timeout), httpx.Client(
                    timeout=self.timeout, follow_redirects=True
                ) as client:
                    response = client.get(
                        self.endpoint, params={"url": url, "omit_script": "1"}
                    )
            except XAccessError as exc:
                log.warning("未发出 oembed 核对请求：%s", exc)
                return None, "x_access"
            except httpx.TimeoutException:
                reason = "timeout"
            except httpx.HTTPError as exc:
                reason = f"http_error: {type(exc).__name__}"
            else:
                if response.status_code == 200:
                    return True, "visible"
                if response.status_code == 404:
                    reason = "not_found"
                else:
                    reason = f"http_{response.status_code}"
            if attempt < self.attempts:
                time.sleep(self.delay)
        log.info("oembed 核对未通过: url=%s reason=%s", url, reason)
        return (False if reason == "not_found" else None), reason


_verifier: TweetVerifier | None = None


def get_verifier() -> TweetVerifier:
    global _verifier
    if _verifier is None:
        _verifier = TweetVerifier()
    return _verifier


def reset_verifier() -> None:
    global _verifier
    _verifier = None
