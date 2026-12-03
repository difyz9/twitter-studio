"""发布队列：队首无图不许饿死后面带图的（P1）+ 无图草稿的可见性。"""

import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import Audit, Draft, Item
from app.scheduler import job_publish


def _image() -> str:
    path = Path(tempfile.gettempdir()) / "studio-queue-image.jpg"
    if not path.exists():
        path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    return str(path)


class FakeProvider:
    def __init__(self):
        self.calls: list[tuple[str, list[str]]] = []

    def post(self, text: str, images=None):
        self.calls.append((text, list(images or [])))
        return {"status": "success", "url": f"https://x.com/hvt2ju/status/{len(self.calls)}"}


@pytest.fixture()
def api(monkeypatch, use_fake_opencli):
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 72)
    monkeypatch.setattr(settings, "daily_limit", 20)
    return use_fake_opencli


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")


@pytest.fixture()
def provider(monkeypatch):
    from app.providers import opencli as opencli_provider

    fake = FakeProvider()
    monkeypatch.setattr(opencli_provider, "get_provider", lambda: fake)
    return fake


def seed_item(session):
    item = Item(source="search", source_url="https://x.com/alpha/status/6101", author="alpha",
                body="seed", metrics={"views": 1}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item_id, body, image_path=""):
    draft = Draft(item_id=item_id, body=body, model="t", score=20.0, summary="s", reason="r",
                  status="approved", image_path=image_path,
                  image_status="ready" if image_path else "failed",
                  created_at=datetime.now(timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_default_batch_publishes_second_draft_past_no_image_head(session, live, provider, monkeypatch):
    """H1：默认 batch=1，队首无图也不能挡住第二条。"""
    monkeypatch.setattr(settings, "publish_batch_size", 1)
    item = seed_item(session)
    head = seed_draft(session, item.id, "队首：没有配图。")
    tail = seed_draft(session, item.id, "第二条：带图，必须发出去。", image_path=_image())

    job_publish()

    session.expire_all()
    assert session.get(Draft, tail.id).status == "published"
    assert session.get(Draft, head.id).status == "approved", "无图草稿原地不动，等人处理"
    assert len(provider.calls) == 1
    assert provider.calls[0][0] == "第二条：带图，必须发出去。"


def test_batch_publishes_until_full_skipping_no_image(session, live, provider, monkeypatch):
    """H2：前三条无图、后面两条带图，batch=2 要发满两条。

    这里把 72 分钟间隔临时设为 0：本用例验的是「候选循环能发满 batch」，
    真实间隔下同一轮里第二条必然被配额挡住（那是 check_publish 的职责，另有用例）。
    """
    monkeypatch.setattr(settings, "publish_batch_size", 2)
    monkeypatch.setattr(settings, "min_gap_minutes", 0)
    item = seed_item(session)
    for index in range(3):
        seed_draft(session, item.id, f"无图 {index}")
    good = [seed_draft(session, item.id, f"带图 {index}", image_path=_image()) for index in range(2)]

    job_publish()

    session.expire_all()
    assert [session.get(Draft, draft.id).status for draft in good] == ["published", "published"]
    assert len(provider.calls) == 2
    assert [text for text, _ in provider.calls] == ["带图 0", "带图 1"]


def test_no_image_drafts_never_reach_provider(client, session, live, provider):
    """H3：image_path 为空的 approved 根本不进候选。"""
    item = seed_item(session)
    seed_draft(session, item.id, "无图草稿")

    job_publish()

    assert provider.calls == []
    status = client.get("/api/status").json()
    sqlite_count = len(
        session.scalars(
            select(Draft).where(Draft.status == "approved", Draft.image_path == "")
        ).all()
    )
    assert status["approved_no_image"] == 1
    assert status["approved_no_image"] == sqlite_count


def test_missing_image_file_marks_failed_and_continues(session, live, provider, monkeypatch):
    """H4：路径有值但文件没了 → failed + audit，且不挡住后面的带图草稿。"""
    monkeypatch.setattr(settings, "publish_batch_size", 1)
    item = seed_item(session)
    ghost = seed_draft(session, item.id, "配图文件已删除。", image_path="/tmp/definitely-missing-image.jpg")
    good = seed_draft(session, item.id, "带图的后一条。", image_path=_image())

    job_publish()

    session.expire_all()
    refreshed = session.get(Draft, ghost.id)
    assert refreshed.status == "failed"
    assert "配图文件缺失" in refreshed.error
    audits = session.scalars(
        select(Audit).where(Audit.action == "publish.skip_no_image")
    ).all()
    assert len(audits) == 1
    assert audits[0].payload == {"draft_id": ghost.id, "reason": "image_missing"}
    assert session.get(Draft, good.id).status == "published"
    assert len(provider.calls) == 1


def test_status_counts_only_approved_without_image(client, session, live):
    """approved_no_image 只数 approved；draft / published 不计。"""
    item = seed_item(session)
    seed_draft(session, item.id, "approved 无图")
    draft = seed_draft(session, item.id, "draft 无图")
    draft.status = "draft"
    session.commit()
    published = seed_draft(session, item.id, "published 无图")
    published.status = "published"
    session.commit()

    assert client.get("/api/status").json()["approved_no_image"] == 1


def test_job_publish_no_candidates_is_noop(session, live, provider):
    job_publish()
    assert provider.calls == []


def test_job_publish_publishes_available_when_short_of_batch(session, live, provider, monkeypatch):
    """batch=2 但只有 1 条可发：发 1 条就结束，不报错、不空转。"""
    monkeypatch.setattr(settings, "publish_batch_size", 2)
    item = seed_item(session)
    only = seed_draft(session, item.id, "只有这一条带图。", image_path=_image())

    job_publish()

    session.expire_all()
    assert session.get(Draft, only.id).status == "published"
    assert len(provider.calls) == 1


def test_dry_run_ignores_image_gate(session, provider, monkeypatch):
    """dry-run 不受图像策略约束：无图草稿照样记 dry_run。"""
    from app.core.models import Publish

    monkeypatch.setattr(settings, "dry_run", True)
    item = seed_item(session)
    draft = seed_draft(session, item.id, "dry-run 不需要配图。")

    job_publish()

    session.expire_all()
    rows = session.scalars(select(Publish)).all()
    assert len(rows) == 1 and rows[0].mode == "dry_run"
    assert session.get(Draft, draft.id).status == "published"


def test_approved_no_image_includes_missing_file(client, session, live):
    """I7：路径在但文件已删，也要算进 approved_no_image，且 DraftOut 带 image_usable。"""
    item = seed_item(session)
    ghost = seed_draft(session, item.id, "文件已删", image_path="/tmp/definitely-missing-image.jpg")
    empty = seed_draft(session, item.id, "没路径")
    good = seed_draft(session, item.id, "正常带图", image_path=_image())

    status = client.get("/api/status").json()
    assert status["approved"] == 3
    assert status["approved_no_image"] == 2, "缺文件的那条也算无图"

    rows = client.get("/api/drafts?status=approved&limit=50").json()["items"]
    usable = {row["id"]: row["image_usable"] for row in rows}
    assert usable[ghost.id] is False
    assert usable[empty.id] is False
    assert usable[good.id] is True
