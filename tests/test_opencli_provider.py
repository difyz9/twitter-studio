"""opencli provider：错误分支、dry-run 短路与 X 请求互斥。"""

import subprocess
import sys

import pytest

from app.core.config import settings
from app.providers.opencli import OpenCLIError, OpenCLIProvider
from app.providers.verify import TweetVerifier


def provider(fake_opencli, **kwargs):
    return OpenCLIProvider(binary=str(fake_opencli), profile="", dry_run=True, **kwargs)


def test_search_parses_rows(fake_opencli):
    rows = provider(fake_opencli).search("AI agent", limit=2)
    assert len(rows) == 2
    assert rows[0]["url"] == "https://x.com/alpha/status/1001"


def test_not_found_reason(fake_opencli):
    bad = OpenCLIProvider(binary=str(fake_opencli.parent / "missing-opencli"), dry_run=True)
    with pytest.raises(OpenCLIError) as exc:
        bad.search("x")
    assert exc.value.reason == "not_found"


def test_timeout_reason(fake_opencli, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCLI_MODE", "sleep")
    monkeypatch.setenv("FAKE_OPENCLI_SLEEP", "3")
    slow = provider(fake_opencli, read_timeout=0.3)
    with pytest.raises(OpenCLIError) as exc:
        slow.search("x")
    assert exc.value.reason == "timeout"


def test_nonzero_reason(fake_opencli, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCLI_MODE", "nonzero")
    with pytest.raises(OpenCLIError) as exc:
        provider(fake_opencli).tweets("alpha")
    assert exc.value.reason == "nonzero"


def test_bad_json_reason(fake_opencli, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCLI_MODE", "bad_json")
    with pytest.raises(OpenCLIError) as exc:
        provider(fake_opencli).trending()
    assert exc.value.reason == "bad_json"


def test_env_error_surfaces_opencli_hint(fake_opencli, monkeypatch):
    """BROWSER_CONNECT 这类失败要把 opencli 的 hint 透传到 detail。"""
    monkeypatch.setenv("FAKE_OPENCLI_MODE", "env_error")
    with pytest.raises(OpenCLIError) as exc:
        provider(fake_opencli).search("x")
    assert exc.value.reason == "nonzero"
    assert "BROWSER_CONNECT" in exc.value.detail
    assert "hint:" in exc.value.detail
    assert "--profile" in exc.value.detail


def test_timeline_returns_rows(fake_opencli):
    rows = provider(fake_opencli).timeline(type="following", limit=2)
    assert rows and rows[0]["id"] == "3001"


def test_timeline_rejects_unknown_type(fake_opencli):
    with pytest.raises(ValueError):
        provider(fake_opencli).timeline(type="home")


def test_list_and_thread_reads(fake_opencli):
    instance = provider(fake_opencli)
    assert instance.list_tweets("111")[0]["id"] == "3101"
    assert instance.lists()[0]["id"] == "111"
    assert instance.thread("3001")[0]["url"].endswith("/3001")


def test_dry_run_post_skips_subprocess(tmp_path):
    """dry-run 下即使二进制不存在也不报错——证明根本没启动子进程。"""
    ghost = OpenCLIProvider(binary=str(tmp_path / "does-not-exist"), dry_run=True)
    result = ghost.post("hello", images=["a.jpg"])
    assert result["dry_run"] is True
    assert result["images"] == ["a.jpg"]


def test_live_post_parses_success(fake_opencli):
    live = OpenCLIProvider(binary=str(fake_opencli), dry_run=False)
    result = live.post("hello")
    assert result["status"] == "success"
    assert result["url"].endswith("/999")


def test_write_failure_raises_nonzero(fake_opencli, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCLI_MODE", "nonzero")
    live = OpenCLIProvider(binary=str(fake_opencli), dry_run=False)
    with pytest.raises(OpenCLIError) as exc:
        live.reply("https://x.com/a/status/1", "solid point")
    assert exc.value.reason == "nonzero"


def test_opencli_and_oembed_wait_for_other_process(fake_opencli, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    instance = provider(fake_opencli, read_timeout=0.1)
    checker = TweetVerifier(timeout=0.1, attempts=1)
    child_script = (
        "import fcntl, sys\n"
        "with open(sys.argv[1], 'ab') as lock:\n"
        "    fcntl.flock(lock, fcntl.LOCK_EX)\n"
        "    print('locked', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", child_script, str(tmp_path / "x-access.lock")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as child:
        assert child.stdout.readline().strip() == "locked"
        with monkeypatch.context() as blocked:
            def unexpected_request(*args, **kwargs):
                pytest.fail("不得在其他进程持锁时发出 X 请求")

            blocked.setattr("app.providers.opencli.subprocess.run", unexpected_request)
            blocked.setattr("app.providers.verify.httpx.Client", unexpected_request)
            with pytest.raises(OpenCLIError, match="本次请求未发送") as exc:
                instance.search("queued")
            assert exc.value.reason == "x_access"
            assert checker.verify("https://x.com/a/status/1") == (None, "x_access")
        child.communicate(timeout=5)

    assert provider(fake_opencli).search("after release")
