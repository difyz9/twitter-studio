"""小红书发布：调用 xiaohongshu-mcp 的 Streamable HTTP MCP 端点。

走 MCP JSON-RPC（`tools/call`），不是它的 REST API —— 这样以后换实现只动这一个文件。
服务端是 `Stateless: true` + JSON 响应，所以不需要 initialize 握手。

不在这里做 dry-run / 审核；由 services.distribute 决定。
"""

from __future__ import annotations

import itertools
import json
from typing import Any

import httpx

from ..core.config import settings
from ..core.logging import get_logger

log = get_logger("providers.xhs")

_ids = itertools.count(1)


class XhsError(RuntimeError):
    """reason: unreachable / timeout / auth_failed / rpc_error / mcp_error / bad_json。"""

    def __init__(self, reason: str, message: str, detail: str = ""):
        super().__init__(message)
        self.reason = reason
        self.detail = detail


class XhsClient:
    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        http_client: httpx.Client | None = None,
    ):
        self.url = (settings.xhs_mcp_url if url is None else url).strip()
        self.token = (settings.xhs_mcp_token if token is None else token).strip()
        self.timeout = timeout or settings.xhs_timeout
        self._http = http_client

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def _base_url(self) -> str:
        base = self.url.rstrip("/")
        return base[: -len("/mcp")] if base.endswith("/mcp") else base

    def _headers(self) -> dict[str, str]:
        headers = {
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        }
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        return headers

    def _post(self, payload: dict, timeout: float) -> httpx.Response:
        client = self._http or httpx
        try:
            return client.post(
                self.url, json=payload, headers=self._headers(), timeout=timeout
            )
        except httpx.TimeoutException as exc:
            raise XhsError("timeout", f"小红书 MCP 超时（{int(timeout)}s）") from exc
        except httpx.HTTPError as exc:
            raise XhsError(
                "unreachable",
                f"连不上小红书 MCP（{self.url}）：{exc}。先确认 bin/xiaohongshu-mcp 在 18060 运行",
            ) from exc

    @staticmethod
    def _payload(response: httpx.Response) -> dict:
        if response.status_code == 401:
            raise XhsError("auth_failed", "小红书 MCP 拒绝了 Token（401）")
        if response.status_code >= 400:
            raise XhsError(
                "rpc_error",
                f"小红书 MCP HTTP {response.status_code}: {response.text[:300]}",
            )
        text = (response.text or "").strip()
        try:
            return json.loads(text)
        except ValueError:
            pass
        # 兼容 SSE 包装：取最后一个 data: 行
        for line in reversed(text.splitlines()):
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except ValueError:
                    continue
        raise XhsError("bad_json", f"小红书 MCP 返回非 JSON: {text[:300]}")

    def call_result(
        self, name: str, arguments: dict | None = None, timeout: float | None = None
    ) -> dict:
        """调用一个 MCP 工具，返回原始 result（含 text/image content）。"""
        payload = {
            "jsonrpc": "2.0",
            "id": next(_ids),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
        response = self._post(payload, timeout or self.timeout)
        data = self._payload(response)
        if data.get("error"):
            error = data["error"]
            raise XhsError(
                "rpc_error",
                str(error.get("message") or error) if isinstance(error, dict) else str(error),
                detail=json.dumps(error, ensure_ascii=False)[:300],
            )
        result = data.get("result") or {}
        if not isinstance(result, dict):
            raise XhsError("bad_json", "小红书 MCP 返回的 result 不是对象")
        return result

    @staticmethod
    def _texts(result: dict) -> list[str]:
        return [
            str(part.get("text") or "")
            for part in result.get("content") or []
            if isinstance(part, dict) and part.get("type") == "text"
        ]

    def call(self, name: str, arguments: dict | None = None, timeout: float | None = None) -> str:
        """调用一个 MCP 工具，返回 text content 拼接；工具报错抛 XhsError。"""
        result = self.call_result(name, arguments, timeout)
        joined = "\n".join(text for text in self._texts(result) if text).strip()
        if result.get("isError"):
            raise XhsError("mcp_error", joined or "小红书 MCP 返回错误")
        return joined

    def available(self, timeout: float = 2.0) -> bool:
        """只探 /health，不触发浏览器；用于页面能力提示。"""
        client = self._http or httpx
        try:
            response = client.get(f"{self._base_url()}/health", timeout=timeout)
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    def login_status(self, timeout: float = 60.0) -> tuple[bool, str]:
        text = self.call("check_login_status", {}, timeout=timeout)
        return ("未登录" not in text), text

    def login_qrcode(self, timeout: float | None = None) -> dict:
        """返回 {logged_in, image(data URI), message}；已登录时 image 为空。"""
        result = self.call_result("get_login_qrcode", {}, timeout=timeout or self.timeout)
        message = "\n".join(text for text in self._texts(result) if text).strip()
        if result.get("isError"):
            raise XhsError("mcp_error", message or "小红书 MCP 获取二维码失败")
        images = [
            part for part in result.get("content") or []
            if isinstance(part, dict) and part.get("type") == "image"
        ]
        if not images:
            return {"logged_in": True, "image": "", "message": message or "已登录"}
        data = str(images[0].get("data") or "")
        mime = str(images[0].get("mimeType") or "image/png")
        uri = data if data.startswith("data:") else f"data:{mime};base64,{data}"
        return {"logged_in": False, "image": uri, "message": message}

    def publish(
        self,
        title: str,
        content: str,
        images: list[str],
        tags: list[str] | None = None,
        is_ai_generated: bool = False,
    ) -> str:
        arguments = {
            "title": title,
            "content": content,
            "images": images,
            "tags": tags or [],
        }
        if is_ai_generated:
            arguments["is_ai_generated"] = True
        return self.call("publish_content", arguments)


_client: XhsClient | None = None


def get_client() -> XhsClient:
    global _client
    if _client is None:
        _client = XhsClient()
    return _client


def reset_client() -> None:
    global _client
    _client = None


def parse_result_note_id(text: str) -> str:
    """成功文本是 `内容发布成功: %+v`；能抠到 NoteID 就顺手存下来，抠不到返回空。"""
    for key in ("NoteID:", "note_id:", "NoteId:"):
        if key in text:
            tail = text.split(key, 1)[1]
            value = tail.lstrip().split()[0].strip(",}")
            return value[:64]
    return ""
