"""DeepSeek（OpenAI 兼容）chat。用 httpx，不引 SDK。

没有 key 时抛 LLMNotConfigured，由路由映射成 503——不允许静默降级成模板文案。
"""

import httpx

from ..core.config import settings
from ..core.logging import get_logger

log = get_logger("providers.llm")


class LLMNotConfigured(RuntimeError):
    """没有配置 DEEPSEEK_API_KEY。"""


class LLMError(RuntimeError):
    """调用失败或返回结构异常。"""


class DeepSeekClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ):
        self.api_key = (settings.deepseek_api_key if api_key is None else api_key).strip()
        self.base_url = (settings.deepseek_base_url if base_url is None else base_url).rstrip("/")
        self.model = settings.deepseek_model if model is None else model
        self.timeout = timeout or settings.llm_timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def chat(self, prompt: str, system: str | None = None, max_tokens: int = 600,
             temperature: float = 0.9) -> str:
        if not self.configured:
            raise LLMNotConfigured("未配置 DEEPSEEK_API_KEY，无法生成文案")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"DeepSeek 请求失败: {exc}") from exc

        if response.status_code != 200:
            raise LLMError(f"DeepSeek HTTP {response.status_code}: {response.text[:300]}")
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"DeepSeek 返回结构异常: {response.text[:300]}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("DeepSeek 返回空内容")
        return content.strip()


_client: DeepSeekClient | None = None


def get_client() -> DeepSeekClient:
    global _client
    if _client is None:
        _client = DeepSeekClient()
    return _client


def reset_client() -> None:
    global _client
    _client = None
