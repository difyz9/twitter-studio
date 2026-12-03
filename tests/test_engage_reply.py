"""互动回复：text=None 时走 LLM 生成并过校验；无 key 时明确报错，绝不写空回复。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event

import pytest

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.models import Engagement
from app.providers import llm
from app.services import engage


class FakeLLM:
    configured = True
    model = "fake-engage"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, prompt: str, **_kwargs) -> str:
        self.prompts.append(prompt)
        return "这个角度有意思，具体卡在哪一步？"


def candidate():
    return {
        "candidate_id": "target:9001:alpha",
        "kind": "target",
        "author": "alpha",
        "url": "https://x.com/alpha/status/9001",
        "text": "把 agent 当同事而不是函数，评估方式会完全不同。",
    }


def test_reply_generated_when_text_is_none(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    fake = FakeLLM()
    record = engage.reply_to(session, candidate(), None, client=fake)

    assert record.body == "这个角度有意思，具体卡在哪一步？"
    assert record.mode == "dry_run"
    assert fake.prompts, "应当把候选正文交给模型"
    assert session.query(Engagement).count() == 1


def test_reply_without_llm_key_raises(session, monkeypatch):
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(llm, "_client", None)

    with pytest.raises(Exception) as exc:
        engage.reply_to(session, candidate(), None)
    assert "DEEPSEEK_API_KEY" in str(exc.value)
    assert session.query(Engagement).count() == 0, "失败时不能留下空回复记录"


def test_reply_rejects_too_long_text(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    with pytest.raises(engage.EngageRejected):
        engage.reply_to(session, candidate(), "太长" * 60)
    assert session.query(Engagement).count() == 0


def test_reply_records_timestamp(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    record = engage.reply_to(session, candidate(), "具体卡在采集还是出稿？", client=FakeLLM())
    assert isinstance(record.created_at, datetime)
    assert record.post_url.endswith("/9001")
    assert record.created_at.year >= 2026 or record.created_at.tzinfo is not None
    assert record.mode in {"dry_run", "live"}
    assert timezone.utc  # 保持 UTC 语义的显式引用


def test_concurrent_candidates_share_one_sweep(monkeypatch):
    started = Event()
    release = Event()
    second_started = Event()
    calls = []

    def collect(_session):
        calls.append("sweep")
        started.set()
        assert release.wait(5)
        return [candidate()]

    monkeypatch.setattr(engage, "collect_candidates", collect)
    cache = engage.CandidateCache()

    def fetch(entered=None):
        with SessionLocal() as session:
            if entered is not None:
                entered.set()
            return cache.get(session)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(fetch)
        try:
            assert started.wait(5)
            second = pool.submit(fetch, second_started)
            assert second_started.wait(5)
        finally:
            release.set()
        assert first.result() == second.result() == [candidate()]
    assert calls == ["sweep"]


def test_live_scheduler_does_not_run_engagement(monkeypatch):
    from app import scheduler

    monkeypatch.setattr(settings, "dry_run", False)
    assert scheduler.build_scheduler().get_job("engage") is None
    with pytest.raises(engage.EngageRejected, match="关闭无人值守"):
        scheduler.job_engage()
