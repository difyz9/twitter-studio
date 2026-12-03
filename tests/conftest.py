"""测试脚手架：临时 SQLite + fake opencli 脚本，绝不碰真实 opencli / LLM / KIE。"""

import os
import site
import sys
import tempfile
import textwrap
from pathlib import Path

# 宿主的 PYTHONPATH 可能指向另一套 Python 版本的 site-packages，会抢在
# .venv 之前解析 pydantic。先把本解释器自己的 site-packages 提到最前。
for _site_packages in reversed([p for p in site.getsitepackages() if p in sys.path]):
    sys.path.remove(_site_packages)
    sys.path.insert(0, _site_packages)

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="studio-tests-"))
os.environ.update({
    "STUDIO_DATABASE_URL": f"sqlite:///{_TMP / 'test.db'}",
    "STUDIO_DATA_DIR": str(_TMP / "data"),
    "STUDIO_DRY_RUN": "1",
    "STUDIO_CACHE_MEDIA": "0",
    "STUDIO_SCHEDULER": "0",
    "STUDIO_REQUIRE_IMAGE": "1",
    "STUDIO_PUBLISH_WORKER": "0",
    "STUDIO_DEEPSEEK_API_KEY": "",
    "STUDIO_KIE_API_KEY": "",
    "DEEPSEEK_API_KEY": "",
    "KIE_API_KEY": "",
    "STUDIO_OPENCLI_PROFILE": "",
    "TWITTER_PUBLISH_USERNAME": "",
    "STUDIO_TWITTER_PUBLISH_USERNAME": "",
    "STUDIO_AUTO_APPROVE": "0",
    "STUDIO_PUBLISH_BATCH_SIZE": "1",
    "TWITTER_DAILY_LIMIT": "20",
    "TWITTER_MIN_GAP_MINUTES": "72",
    "TWITTER_ACTIVE_HOURS": "7-23",
    "ENGAGE_MAX_PER_DAY": "4",
    "ENGAGE_MIN_GAP_MINUTES": "60",
    "ENGAGE_MAX_PER_TARGET_PER_DAY": "1",
})

FAKE_OPENCLI = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    import json, os, sys, time

    mode = os.environ.get("FAKE_OPENCLI_MODE", "ok")
    if mode in ("sleep", "timeout"):
        time.sleep(float(os.environ.get("FAKE_OPENCLI_SLEEP", "3")))
    if mode == "nonzero":
        sys.stderr.write("fake opencli failure\\n")
        sys.exit(2)
    if mode == "bad_json":
        print("<<not json at all>>")
        sys.exit(0)
    if mode == "env_error":
        print(json.dumps({"ok": False, "error": {
            "code": "BROWSER_CONNECT",
            "message": "Multiple Browser Bridge profiles are connected",
            "hint": "Select one with --profile <name>, OPENCLI_PROFILE=<name>",
        }}))
        sys.exit(0)

    argv = sys.argv[1:]
    command = ""
    for token in argv:
        if token in ("search", "tweets", "trending", "notifications", "post", "reply",
                     "thread", "timeline", "list-tweets", "lists"):
            command = token
            break

    def fresh_row(tid, author, text, minutes, likes, replies, retweets, views):
        stamp = time.strftime("%a %b %d %H:%M:%S +0000 %Y",
                              time.gmtime(time.time() - minutes * 60))
        return {
            "id": tid, "author": author, "text": text, "created_at": stamp,
            "likes": likes, "retweets": retweets, "replies": replies,
            "views": views, "url": f"https://x.com/{author}/status/{tid}",
            "has_media": False, "media_urls": [],
        }

    rows = [
        {
            "id": "1001", "author": "alpha", "text": "AI agent 在真实工作流里最缺的是可观测性",
            "created_at": "Wed Dec 02 00:30:10 +0000 2026",
            "likes": 12, "retweets": 3, "replies": 4, "views": "1500",
            "url": "https://x.com/alpha/status/1001", "has_media": False, "media_urls": [],
        },
        {
            "id": "1002", "author": "beta", "text": "把 agent 当同事而不是函数，评估方式会完全不同",
            "created_at": "Wed Dec 02 01:10:00 +0000 2026",
            "likes": 30, "retweets": 6, "replies": 2, "views": "4200",
            "url": "https://x.com/beta/status/1002", "has_media": True,
            "media_urls": ["https://pbs.twimg.com/media/x.jpg"],
        },
    ]

    if command in ("post", "reply"):
        print(json.dumps({"ok": True, "data": [{"status": "success",
                                                "url": "https://x.com/me/status/999"}]}))
    elif command == "trending":
        print(json.dumps({"ok": True, "data": [{"topic": "AI agent", "rank": 1},
                                              {"topic": "开源模型", "rank": 2}]}))
    elif command == "notifications":
        print(json.dumps({"ok": True, "data": [
            {"action": "mention_icon", "author": "gamma", "text": "你怎么看 agent 的记忆问题？",
             "url": "https://x.com/gamma/status/2001"},
        ]}))
    elif command == "timeline":
        print(json.dumps({"ok": True, "data": [
            fresh_row("3001", "alpha", "agent 的记忆策略：先写检索日志，再谈长期记忆", 6, 180, 12, 9, 6200),
            fresh_row("3002", "beta", "把 agent 当成同事而不是函数，评估标准会完全不同", 150, 300, 40, 20, 9000),
            fresh_row("3003", "gamma", "这条已经爆了，回复只会被淹掉：5000 赞 200 回复", 3, 5000, 200, 80, 90000),
        ]}))
    elif command == "list-tweets":
        print(json.dumps({"ok": True, "data": [
            fresh_row("3101", "delta", "开源模型的推理成本这周又降了 30%", 25, 90, 8, 12, 4000),
        ]}))
    elif command == "lists":
        print(json.dumps({"ok": True, "data": [{"id": "111", "name": "AI 观察"}]}))
    elif command == "thread":
        index = argv.index("thread")
        tid = argv[index + 1] if len(argv) > index + 1 else "0"
        print(json.dumps({"ok": True, "data": [
            {"id": tid, "author": "root", "text": "原帖正文",
             "url": f"https://x.com/root/status/{tid}"},
            {"id": "9001", "author": "reply1", "text": "这个角度我不同意，成本被低估了"},
            {"id": "9002", "author": "reply2", "text": "我们团队上周试过，延迟反而更高"},
        ]}))
    elif command in ("search", "tweets"):
        print(json.dumps({"ok": True, "data": rows}))
    else:
        print(json.dumps({"ok": True, "data": rows}))
    '''
)

@pytest.fixture()
def fake_opencli(tmp_path):
    script = tmp_path / "opencli"
    script.write_text(FAKE_OPENCLI, encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.fixture(autouse=True)
def clean_db():
    from app.core import models
    from app.core.db import engine

    models.Base.metadata.drop_all(engine)
    models.Base.metadata.create_all(engine)
    yield


@pytest.fixture()
def session():
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def use_fake_opencli(monkeypatch, fake_opencli):
    """把 provider 指到 fake 脚本，并保持 dry-run。"""
    from app.core.config import settings
    from app.providers import opencli

    monkeypatch.setattr(settings, "opencli_bin", str(fake_opencli))
    monkeypatch.setattr(settings, "dry_run", True)
    opencli.reset_provider()
    yield fake_opencli
    opencli.reset_provider()


class FakeVerifier:
    """默认「可见」的离线核对器；测试要模拟查不到时自行覆盖。"""

    def __init__(self, visible: bool | None = True, reason: str = "visible"):
        self.visible = visible
        self.reason = reason
        self.calls: list[str] = []

    def verify(self, url: str):
        self.calls.append(url)
        return self.visible, self.reason


@pytest.fixture(autouse=True)
def offline_verifier(monkeypatch):
    """任何测试都不许真的去请求 oembed。"""
    from app.providers import verify

    fake = FakeVerifier()
    monkeypatch.setattr(verify, "get_verifier", lambda: fake)
    yield fake
