"""CLI 的 --live 语义：publish/engage 默认强制 dry-run，run all 默认不含写任务。"""

import json
from datetime import datetime, timezone

import pytest

from app import cli
from app.core.config import settings
from app.core.models import Draft, Item, Publish

def _test_image() -> str:
    """写一张最小的假 jpg：图像策略下 live 发布必须有图。"""
    import tempfile
    from pathlib import Path as _Path

    path = _Path(tempfile.gettempdir()) / "studio-test-image.jpg"
    if not path.exists():
        path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    return str(path)



def seed_approved(session, body="CLI 测试文案，含数字 42。"):
    item = Item(source="search", source_url="https://x.com/alpha/status/8001", author="alpha",
                body="seed", metrics={"views": 10}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    draft = Draft(item_id=item.id, body=body, model="seed", score=1.0, summary="s",
                  reason="r", status="approved", created_at=datetime.now(timezone.utc),
                  image_path=_test_image(), image_status="ready")
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_publish_without_live_is_forced_dry_run(session, monkeypatch, capsys):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")
    monkeypatch.setattr(settings, "active_hours", "0-23")
    seed_approved(session)

    assert cli.main(["run", "publish", "--once"]) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["dry_run_forced"] is True

    session.expire_all()
    assert {row.mode for row in session.query(Publish).all()} == {"dry_run"}
    assert settings.dry_run is False, "跑完要恢复原值"


def test_publish_with_live_uses_real_gate(session, monkeypatch, capsys, use_fake_opencli):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")
    monkeypatch.setattr(settings, "active_hours", "0-23")
    seed_approved(session, body="live 发布测试，含数字 7。")

    assert cli.main(["run", "publish", "--once", "--live"]) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["dry_run_forced"] is False

    session.expire_all()
    rows = session.query(Publish).all()
    assert {row.mode for row in rows} == {"live"}
    assert rows[0].verified is True


def test_run_all_without_live_skips_write_jobs(capsys, monkeypatch):
    hits: list[str] = []
    for name in list(cli.JOBS):
        monkeypatch.setitem(cli.JOBS, name, (name, (lambda n=name: hits.append(n))))

    assert cli.main(["run", "all"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert hits == ["search", "users", "watch", "topics", "measure", "quality", "compose"]
    assert [row["job"] for row in rows] == hits


def test_run_all_live_includes_publish_but_not_engage(capsys, monkeypatch):
    hits: list[str] = []
    for name in list(cli.JOBS):
        monkeypatch.setitem(cli.JOBS, name, (name, (lambda n=name: hits.append(n))))

    assert cli.main(["run", "all", "--live"]) == 0
    assert hits == [
        "search", "users", "watch", "topics", "measure", "quality", "compose", "publish",
    ]


def test_engage_live_is_rejected(capsys, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setitem(cli.JOBS, "engage", ("互动演练", lambda: pytest.fail("不得执行真实互动")))

    assert cli.main(["run", "engage", "--live"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False
    assert "仅支持 dry-run" in result["detail"]["error"]


def test_help_documents_live_flag(capsys):
    with pytest.raises(SystemExit):
        cli.main(["run", "--help"])
    out = capsys.readouterr().out
    assert "--live" in out
    assert "dry-run" in out
