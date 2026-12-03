"""KIE 配图：gpt-image-2-text-to-image。

接口与 twitter-agent-workflow/scripts/pipeline/image.py 一致：
POST /api/v1/jobs/createTask → 轮询 GET /api/v1/jobs/recordInfo?taskId=…
成功结果在 data.resultJson.resultUrls。

没有 key 时 `configured` 为 False，调用方把草稿标记成 image_status="skipped"，
不阻断出稿。
"""

import json
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx

from ..core.config import settings
from ..core.logging import get_logger

log = get_logger("providers.imagegen")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_BYTES = 20 * 1024 * 1024


class ImageError(RuntimeError):
    pass


class ImageClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        poll_interval: float | None = None,
        task_timeout: float | None = None,
    ):
        self.api_key = (settings.kie_api_key if api_key is None else api_key).strip()
        self.base_url = (settings.kie_base_url if base_url is None else base_url).rstrip("/")
        self.model = settings.kie_image_model if model is None else model
        self.poll_interval = settings.kie_poll_interval if poll_interval is None else poll_interval
        self.task_timeout = settings.kie_task_timeout if task_timeout is None else task_timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self.configured:
            raise ImageError("未配置 KIE_API_KEY，无法生成配图")
        try:
            with httpx.Client(timeout=60) as client:
                response = client.request(
                    method,
                    self.base_url + path,
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.HTTPError as exc:
            raise ImageError(f"KIE 请求失败: {exc}") from exc
        if response.status_code != 200:
            raise ImageError(f"KIE HTTP {response.status_code}: {response.text[:300]}")
        try:
            body = response.json()
        except ValueError as exc:
            raise ImageError(f"KIE 响应不是 JSON: {response.text[:300]}") from exc
        if not isinstance(body, dict) or body.get("code") != 200 or not isinstance(body.get("data"), dict):
            raise ImageError(f"KIE 响应异常: {str(body)[:300]}")
        return body["data"]

    def _wait(self, task_id: str) -> str:
        deadline = time.monotonic() + self.task_timeout
        while True:
            task = self._request("GET", "/api/v1/jobs/recordInfo?" + urlencode({"taskId": task_id}))
            state = task.get("state")
            if state == "fail":
                raise ImageError(f"KIE 任务失败: {task.get('failCode', '')} {task.get('failMsg', '')}")
            if state == "success":
                result = task.get("resultJson")
                if isinstance(result, str):
                    try:
                        result = json.loads(result)
                    except ValueError as exc:
                        raise ImageError("KIE resultJson 无法解析") from exc
                urls = result.get("resultUrls") if isinstance(result, dict) else None
                if not isinstance(urls, list) or not urls or not str(urls[0]).startswith("https://"):
                    raise ImageError("KIE 成功结果缺少 resultUrls")
                return str(urls[0])
            if state not in ("waiting", "queuing", "generating"):
                raise ImageError(f"KIE 任务状态未知: {state}")
            if time.monotonic() >= deadline:
                raise ImageError(f"等待 KIE 任务超时: {task_id}")
            time.sleep(self.poll_interval)

    def generate(self, prompt: str, dest_dir: Path | None = None,
                 aspect_ratio: str = "16:9") -> Path:
        """生成一张图并落盘到 media/generated/<日期>/，返回本地路径。"""
        task = self._request(
            "POST",
            "/api/v1/jobs/createTask",
            {
                "model": self.model,
                "input": {
                    "prompt": prompt,
                    "resolution": "1K",
                    "aspect_ratio": aspect_ratio,
                },
            },
        )
        task_id = task.get("taskId")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ImageError("KIE 创建任务未返回 taskId")
        url = self._wait(task_id)
        return self._download(url, dest_dir or settings.media_dir)

    def _download(self, url: str, root: Path) -> Path:
        folder = Path(root) / "generated" / datetime.now().strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with httpx.Client(timeout=120) as client:
                response = client.get(url)
        except httpx.HTTPError as exc:
            raise ImageError(f"配图下载失败: {exc}") from exc
        if response.status_code != 200:
            raise ImageError(f"配图下载 HTTP {response.status_code}")
        content = response.content[:MAX_BYTES]
        if content.startswith(PNG_MAGIC):
            suffix = ".png"
        elif content.startswith(JPEG_MAGIC):
            suffix = ".jpg"
        else:
            raise ImageError("配图下载结果不是 PNG/JPEG")
        target = folder / f"{datetime.now().strftime('%H%M%S')}{suffix}"
        target.write_bytes(content)
        log.info("配图已保存: %s", target)
        return target


_client: ImageClient | None = None


def get_client() -> ImageClient:
    global _client
    if _client is None:
        _client = ImageClient()
    return _client


def reset_client() -> None:
    global _client
    _client = None
