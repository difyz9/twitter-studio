"""同一数据目录的服务与 CLI 进程共享一个 X 请求时隙。"""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, sleep

from ..core.config import settings


class XAccessError(RuntimeError):
    pass


@contextmanager
def x_request(wait_timeout: float) -> Iterator[None]:
    path = settings.data_dir / "x-access.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("ab")
    except OSError as exc:
        raise XAccessError(f"无法打开 X 请求锁：{exc}") from exc

    with handle:
        deadline = monotonic() + wait_timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise XAccessError("等待其他 X 请求结束超时；本次请求未发送") from exc
                sleep(min(0.1, remaining))
            except OSError as exc:
                raise XAccessError(f"无法获取 X 请求锁：{exc}") from exc
        yield
