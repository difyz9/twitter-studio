"""CLI：六个任务值、单行 JSON 摘要、成功 0 / 失败 1。"""

import json

import pytest

from app import cli

JOB_NAMES = ["search", "users", "compose", "publish", "engage", "engage-queue", "report"]


def test_help_lists_all_jobs(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in [*JOB_NAMES, "all"]:
        assert name in out

    with pytest.raises(SystemExit):
        cli.main(["run", "--help"])
    run_help = capsys.readouterr().out
    for name in [*JOB_NAMES, "all"]:
        assert name in run_help


def test_run_publish_prints_one_json_line(capsys, monkeypatch):
    calls = []
    monkeypatch.setitem(cli.JOBS, "publish", ("自动发布", lambda: calls.append(1)))

    assert cli.main(["run", "publish", "--once"]) == 0
    out = capsys.readouterr().out.strip()
    assert "\n" not in out
    payload = json.loads(out)
    assert payload["job"] == "publish"
    assert payload["ok"] is True
    assert isinstance(payload["elapsed_ms"], int)
    assert calls == [1]


def test_failure_exits_1(capsys, monkeypatch):
    def boom() -> None:
        raise RuntimeError("opencli nonzero")

    monkeypatch.setitem(cli.JOBS, "publish", ("自动发布", boom))

    assert cli.main(["run", "publish"]) == 1
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["ok"] is False
    assert "opencli nonzero" in payload["detail"]["error"]


def test_run_all_covers_read_only_jobs(capsys, monkeypatch):
    """`run all` 默认不含写任务；`run all --live` 才追加 publish/engage（见 test_cli_live.py）。"""
    hits: list[str] = []
    for name in list(cli.JOBS):
        monkeypatch.setitem(cli.JOBS, name, (name, (lambda n=name: hits.append(n))))

    assert cli.main(["run", "all"]) == 0
    lines = [json.loads(row) for row in capsys.readouterr().out.strip().splitlines()]
    assert [row["job"] for row in lines] == [
        "search", "users", "watch", "topics", "measure", "quality", "compose",
    ]
    assert hits == ["search", "users", "watch", "topics", "measure", "quality", "compose"]
    assert all(row["ok"] for row in lines)


def test_unknown_job_rejected(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["run", "nope"])
    assert exc.value.code != 0
