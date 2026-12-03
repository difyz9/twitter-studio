"""默认阈值回归：不 monkeypatch auto_approve_min_score，只看真实分数是否越过 15.0。"""

import pytest

from app.core.config import settings
from app.core.models import Audit, Item
from app.services import compose


class FakeLLM:
    configured = True
    model = "fake-default-threshold"

    def chat(self, *_args, **_kwargs) -> str:
        return "这是一条用于阈值回归的测试文案，包含一个数字 42，并以问句结尾？"


class FakeImageClient:
    configured = True

    def __init__(self, path):
        self.path = path

    def generate(self, prompt: str):
        return self.path


class BrokenImageClient:
    configured = True

    def generate(self, prompt: str):
        raise RuntimeError("KIE 402 余额不足")


@pytest.fixture()
def fake_image(monkeypatch, tmp_path):
    from app.providers import imagegen

    path = tmp_path / "auto.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    monkeypatch.setattr(imagegen, "get_client", lambda: FakeImageClient(path))
    # 配图提示词本来要再调一次 LLM，这里直接给定，只验图像策略
    monkeypatch.setattr(compose, "build_image_prompt", lambda item, body: "calm AI illustration")
    return path


def seed_item(session, metrics: dict, url: str):
    item = Item(source="search", source_url=url, author="alpha",
                body="素材正文，用于计算长度加成。" * 3,
                metrics=metrics, media=[], status="new")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_default_threshold_approves_high_score(session, monkeypatch, fake_image):
    assert settings.auto_approve_min_score == 15.0, "默认阈值必须是 15.0"
    monkeypatch.setattr(settings, "auto_approve", True)  # 只开开关，不动阈值

    item = seed_item(
        session,
        {"views": 100000, "likes": 1000, "replies": 200, "retweets": 100},
        "https://x.com/alpha/status/9101",
    )
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())

    assert draft.score > 15.0
    assert draft.status == "approved"
    audits = session.query(Audit).filter_by(action="draft.auto_approve").all()
    assert len(audits) == 1 and audits[0].payload["draft_id"] == draft.id


def test_default_threshold_keeps_low_score_as_draft(session, monkeypatch, fake_image):
    monkeypatch.setattr(settings, "auto_approve", True)

    item = seed_item(
        session,
        {"views": 100, "likes": 5, "replies": 0, "retweets": 0},
        "https://x.com/alpha/status/9102",
    )
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())

    assert draft.score < 15.0
    assert draft.status == "draft"
    assert session.query(Audit).filter_by(action="draft.auto_approve").all() == []


def test_image_failure_blocks_auto_approve(session, monkeypatch):
    """KIE 挂了就停在 draft：宁可等人点，也不发一条没配图、也没人看过的稿。"""
    from app.providers import imagegen

    monkeypatch.setattr(settings, "auto_approve", True)
    monkeypatch.setattr(imagegen, "get_client", lambda: BrokenImageClient())

    item = seed_item(
        session,
        {"views": 100000, "likes": 1000, "replies": 200, "retweets": 100},
        "https://x.com/alpha/status/9103",
    )
    draft = compose.create_draft(session, item.id, llm_client=FakeLLM())

    assert draft.image_status == "failed"
    assert draft.error.startswith("配图失败")
    assert draft.score > 15.0
    assert draft.status == "draft", "没有 ready 的配图不许自动过审"
    assert session.query(Audit).filter_by(action="draft.auto_approve").all() == []
