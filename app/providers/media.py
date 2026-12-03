"""采集素材下载：只接受 pbs.twimg.com 的图片，按内容哈希命名。

分发给 X/QQ 需要本地文件；opencli 与 tencent-channel-cli 都不吃远端 URL。
只下载图片（含视频封面），不下载 video.twimg.com 的 mp4——两个目标端都没有
可靠的视频上传路径。
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..core.logging import get_logger

log = get_logger("providers.media")

ALLOWED_HOSTS = {"pbs.twimg.com"}
ALLOWED_PREFIXES = ("/media/", "/amplify_video_thumb/")
MAX_BYTES = 15 * 1024 * 1024
IMAGE_EXTS = {"jpg", "png", "gif", "webp"}

# opencli 的 Browser Bridge 在缺少 CDP 上传能力时会退回 base64；
# base64 超过 ~500K 会触发 sendCommand 超时。压到 300KB 以内最稳。
X_MAX_IMAGE_BYTES = 300_000


class MediaError(RuntimeError):
    pass


def is_image_url(url: str) -> bool:
    parsed = urlparse(str(url or ""))
    return (
        parsed.scheme == "https"
        and parsed.hostname in ALLOWED_HOSTS
        and parsed.username is None
        and parsed.password is None
        and parsed.port in (None, 443)
        and parsed.path.startswith(ALLOWED_PREFIXES)
    )


def detect_image_ext(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_x_image(path: Path | str, *, max_bytes: int = X_MAX_IMAGE_BYTES) -> Path:
    """把 X 配图压到 max_bytes 以内；macOS 用 sips，失败则原样返回。

    opencli 在扩展不支持 CDP 文件上传时会退回 base64，大图会触发
    `sendCommand: max attempts exhausted`；压缩是项目侧最稳的兜底。
    """
    source = Path(path)
    if not source.exists() or source.stat().st_size <= max_bytes:
        return source
    if source.suffix.lower() == ".gif":
        log.warning("GIF 不压缩（会丢动画）: %s", source)
        return source
    sips = shutil.which("sips")
    if not sips:
        log.warning("找不到 sips，无法压缩 X 配图: %s", source)
        return source

    target = source.with_name(f"{source.stem}-x.jpg")
    for edge, quality in ((1600, 60), (1200, 45), (900, 35)):
        try:
            subprocess.run(
                [sips, "-Z", str(edge), "-s", "format", "jpeg",
                 "-s", "formatOptions", str(quality), str(source), "--out", str(target)],
                check=True, capture_output=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("X 配图压缩失败（%s）：%s", source, exc)
            return source
        if target.exists() and target.stat().st_size <= max_bytes:
            log.info("X 配图已压缩: %s -> %s（%d bytes）", source, target,
                     target.stat().st_size)
            return target
    return target if target.exists() else source


def download_image(
    url: str, folder: Path, prefix: str = "", *, timeout: float = 30.0
) -> tuple[Path, str]:
    """下载一张图，返回 (本地路径, sha256)。同哈希文件已存在则直接复用。"""
    if not is_image_url(url):
        raise MediaError(f"不支持的图片地址: {url[:120]}")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            response = client.get(url)
    except httpx.HTTPError as exc:
        raise MediaError(f"图片下载失败: {exc}") from exc
    if response.status_code != 200:
        raise MediaError(f"图片下载 HTTP {response.status_code}")
    data = response.content
    if not data or len(data) > MAX_BYTES:
        raise MediaError(f"图片大小异常: {len(data)} bytes")
    ext = detect_image_ext(data)
    if ext not in IMAGE_EXTS:
        raise MediaError("下载结果不是 JPG/PNG/GIF/WEBP")

    digest = hashlib.sha256(data).hexdigest()
    stem = f"{prefix}-" if prefix else ""
    target = folder / f"{stem}{digest[:16]}.{ext}"
    if not target.exists():
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)
    log.info("素材已保存: %s", target)
    return target, digest
