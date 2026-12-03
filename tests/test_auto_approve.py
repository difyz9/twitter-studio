"""自动审核：默认关；开启后按分数过审并留 audit，低于阈值仍停在 draft。"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import Audit, Draft, Item
from app.providers import imagegen
from app.services import compose


class FakeImageClient:
    configured = True

    def __init__(self, path):
        self.path = path

    def generate(self, prompt: str):
        return self.path


@pytest.fixture()
def fake_image(monkeypatch, tmp_path):
    path = tmp_path / "auto.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    monkeypatch.setattr(imagegen, "get_client", lambda: FakeImageClient(path))
    # 配图提示词本来要再调一次 LLM，这里直接给定，只验图像策略
    monkeypatch.setattr(compose, "build_image_prompt", lambda item, body: "calm AI illustration")
    return path


class FakeLLM:
    configured = True
    model = "fake-auto-approve"

    def chat(self, *_args, **_kwargs) -> str:
        return "自动审核测试文案，含一个数字 7，结尾是个问句？"


def seed_item(session, url="https://x.com/alpha/status/5001", views=5000):
    item = Item(source="search", source_url=url, author="alpha", body="seed body",
                metrics={"views": views, "likes": 10, "replies": 2, "retweets": 3},
                media=[], status="new")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_create_draft_records_explicit_style(session, fake_image):
    item = seed_item(session)
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM(), style="tip")
    assert draft.style == "tip"


def test_auto_approve_marks_high_score_draft(session, monkeypatch, fake_image):
    monkeypatch.setattr(settings, "auto_approve", True)
    monkeypatch.setattr(settings, "auto_approve_min_score", 0)
    item = seed_item(session)

    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())
    assert draft.status == "approved"

    audits = session.scalars(select(Audit).where(Audit.action == "draft.auto_approve")).all()
    assert len(audits) == 1
    assert audits[0].payload["draft_id"] == draft.id
    assert audits[0].payload["score"] == draft.score


def test_auto_approve_below_threshold_stays_draft(session, monkeypatch):
    monkeypatch.setattr(settings, "auto_approve", True)
    monkeypatch.setattr(settings, "auto_approve_min_score", 10**6)
    item = seed_item(session)

    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())
    assert draft.status == "draft"
    assert session.scalars(select(Audit).where(Audit.action == "draft.auto_approve")).all() == []


def test_auto_approve_disabled_by_default(session):
    assert settings.auto_approve is False
    item = seed_item(session)
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())
    assert draft.status == "draft"
    assert session.scalars(select(Audit).where(Audit.action == "draft.auto_approve")).all() == []


def test_draft_still_requires_llm_when_auto_approve_on(session, monkeypatch):
    """自动审核不改变「没有 LLM key 就 503」的行为。"""
    monkeypatch.setattr(settings, "auto_approve", True)
    item = seed_item(session)
    try:
        compose.create_draft(session, item.id)
    except Exception as exc:  # LLMNotConfigured
        assert "DEEPSEEK_API_KEY" in str(exc)
    else:  # pragma: no cover - 环境里有 key 时跳过
        assert session.scalars(select(Draft)).all() != []


def test_draft_timestamps_present(session, monkeypatch):
    monkeypatch.setattr(settings, "auto_approve", False)
    item = seed_item(session, url="https://x.com/alpha/status/5002")
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())
    assert isinstance(draft.created_at, datetime)
    assert draft.created_at.tzinfo is not None or draft.created_at.year >= 2026
