"""质量分析：引擎工厂、解析重试、幂等、阈值、API 契约、O4 可测性。"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.analysis import AnalysisFailed, AnalyzerUnavailable, get_analyzer
from app.analysis.schemas import EditorOutput, QualityReport
from app.core.config import settings
from app.core.models import Draft, Item, QualityReportRow
from app.services import quality


def make_report(total=80, verdict="publish", reason="值得二次加工：有具体方法与数据"):
    return QualityReport(
        virality=70, heat=60, novelty=75, audience_fit=80, risk=10, total=total,
        verdict=verdict, reason=reason, angle="把方法拆成三步", hook="我也踩过这个坑",
    )


class FakeAnalyzer:
    name = "fake"
    _model_name = "fake-model"

    def __init__(self, report=None, body="原创草稿：把重复操作写成脚本，一天省两小时。"):
        self.report = report or make_report()
        self.body = body
        self.analyze_calls = 0
        self.edit_calls = 0

    def analyze(self, *, author, text, metrics=None):
        self.analyze_calls += 1
        return self.report

    def edit(self, *, text, angle, hook):
        self.edit_calls += 1
        return EditorOutput(body=self.body)


class BrokenAnalyzer:
    name = "broken"
    _model_name = "broken"

    def analyze(self, **_kwargs):
        raise RuntimeError("模型超时")


def seed_item(session, body="AI 工具效率：把重复操作写成脚本", status="new", url="https://x.com/a/status/9001"):
    item = Item(source="search", source_url=url, author="alpha", body=body,
                metrics={"views": 1000}, media=[], status=status)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


# ── 工厂 ──────────────────────────────────────────────────────


def test_get_analyzer_llm_does_not_need_agentscope():
    analyzer = get_analyzer("llm")
    assert analyzer.name == "llm"


def test_get_analyzer_unknown_engine_raises():
    with pytest.raises(AnalyzerUnavailable) as exc:
        get_analyzer("nope")
    assert "agentscope" in str(exc.value) and "llm" in str(exc.value)


def test_get_analyzer_agentscope_missing_reports_hint(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("agentscope"):
            raise ImportError("No module named 'agentscope'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(AnalyzerUnavailable) as exc:
        get_analyzer("agentscope")
    assert "STUDIO_ANALYZER=llm" in str(exc.value)


# ── 解析重试 ──────────────────────────────────────────────────


class FlakyClient:
    configured = True
    model = "flaky"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, *_args, **_kwargs):
        self.calls += 1
        return self.replies.pop(0)


def test_llm_analyzer_retries_once_then_succeeds():
    from app.analysis.llm_analyzer import LLMAnalyzer

    good = json.dumps({"virality": 60, "heat": 50, "novelty": 70, "audience_fit": 80,
                       "risk": 10, "total": 75, "verdict": "publish",
                       "reason": "有方法", "angle": "拆步骤", "hook": "我试过"})
    client = FlakyClient(["不是 JSON", good])
    report = LLMAnalyzer(client=client).analyze(author="a", text="t")
    assert report.total == 75
    assert client.calls == 2


def test_llm_analyzer_gives_up_after_one_retry():
    from app.analysis.llm_analyzer import LLMAnalyzer

    client = FlakyClient(["nope", "still nope"])
    with pytest.raises(AnalysisFailed):
        LLMAnalyzer(client=client).analyze(author="a", text="t")
    assert client.calls == 2


# ── analyze_item / batch ─────────────────────────────────────


def test_analyze_item_is_idempotent(session):
    item = seed_item(session)
    analyzer = FakeAnalyzer()
    first = quality.analyze_item(session, item, analyzer=analyzer)
    second = quality.analyze_item(session, item, analyzer=analyzer)
    assert first.total == second.total == 80
    assert analyzer.analyze_calls == 1, "已有报告不该再花钱"
    session.refresh(item)
    assert item.quality_total == 80
    assert item.quality_verdict == "publish"


def test_analyze_item_force_recomputes(session):
    item = seed_item(session)
    analyzer = FakeAnalyzer()
    quality.analyze_item(session, item, analyzer=analyzer)
    quality.analyze_item(session, item, analyzer=analyzer, force=True)
    assert analyzer.analyze_calls == 2


def test_analyze_failure_keeps_report_row_with_error(session):
    item = seed_item(session)
    with pytest.raises(RuntimeError):
        quality.analyze_item(session, item, analyzer=BrokenAnalyzer())
    row = session.scalar(select(QualityReportRow).where(QualityReportRow.item_id == item.id))
    assert row is not None and "模型超时" in row.error


def test_analyze_batch_only_new_items_without_report(session):
    a = seed_item(session, url="https://x.com/a/status/9101")
    b = seed_item(session, url="https://x.com/a/status/9102")
    seed_item(session, url="https://x.com/a/status/9103", status="drafted")
    analyzer = FakeAnalyzer()
    quality.analyze_item(session, a, analyzer=analyzer)

    counts = quality.analyze_batch(session, limit=10, analyzer=analyzer)
    assert counts["analyzed"] == 1, "已有报告 / 非 new 的都不该再分析"
    assert analyzer.analyze_calls == 2
    session.refresh(b)
    assert b.quality_verdict == "publish"


def test_analyze_batch_counts_verdicts(session):
    seed_item(session, url="https://x.com/a/status/9201")
    seed_item(session, url="https://x.com/a/status/9202")
    counts = quality.analyze_batch(session, limit=10, analyzer=FakeAnalyzer())
    assert {k: counts[k] for k in ("analyzed", "publish", "maybe", "skip", "failed")} == {
        "analyzed": 2, "publish": 2, "maybe": 0, "skip": 0, "failed": 0
    }


# ── refine 门槛 ───────────────────────────────────────────────


def _analyzed(session, total=80, verdict="publish"):
    item = seed_item(session, url=f"https://x.com/a/status/9{total}{len(verdict)}")
    quality.analyze_item(session, item, analyzer=FakeAnalyzer(make_report(total, verdict)))
    return item


def test_refine_rejects_below_threshold(session, monkeypatch):
    monkeypatch.setattr(settings, "analyze_min_total", 65)
    item = _analyzed(session, total=64)
    with pytest.raises(quality.QualityRejected) as exc:
        quality.refine(session, item.id, analyzer=FakeAnalyzer())
    assert "低于阈值" in str(exc.value)


def test_refine_accepts_at_threshold(session, monkeypatch):
    monkeypatch.setattr(settings, "analyze_min_total", 65)
    item = _analyzed(session, total=65)
    draft = quality.refine(session, item.id, analyzer=FakeAnalyzer())
    assert draft.body.startswith("原创草稿")
    assert draft.score == 65, "草稿分 = 报告总分"
    assert draft.reason.startswith("值得二次加工")
    assert draft.image_status in {"ready", "skipped", "failed"}


def test_refine_rejects_non_publish_verdict(session):
    item = _analyzed(session, total=90, verdict="maybe")
    with pytest.raises(quality.QualityRejected) as exc:
        quality.refine(session, item.id, analyzer=FakeAnalyzer())
    assert "maybe" in str(exc.value)


def test_refine_rejects_second_draft_without_force(session):
    item = _analyzed(session, total=90)
    quality.refine(session, item.id, analyzer=FakeAnalyzer())
    with pytest.raises(quality.QualityRejected) as exc:
        quality.refine(session, item.id, analyzer=FakeAnalyzer())
    assert "已有草稿" in str(exc.value)
    # force 重做时正文会变（同一文案会被指纹去重拦掉，这是 compose 的保护）
    quality.refine(session, item.id, force=True,
                   analyzer=FakeAnalyzer(body="另一版：把脚本拆成三步，先自动整理再定时跑。"))
    assert len(session.scalars(select(Draft).where(Draft.item_id == item.id)).all()) == 2


# ── API ──────────────────────────────────────────────────────


@pytest.fixture()
def fake_engine(monkeypatch):
    engine = FakeAnalyzer()
    monkeypatch.setattr(quality, "get_analyzer", lambda name=None: engine)
    return engine


def test_quality_api_flow(client, session, fake_engine):
    item = seed_item(session, url="https://x.com/a/status/9301")

    analyzed = client.post("/api/quality/analyze", json={"limit": 5}).json()
    assert {k: analyzed[k] for k in ("analyzed", "publish", "maybe", "skip", "failed")} == {
        "analyzed": 1, "publish": 1, "maybe": 0, "skip": 0, "failed": 0
    }
    assert analyzed["aborted"] is False

    report = client.get(f"/api/items/{item.id}/quality").json()
    assert report["total"] == 80 and report["reason"]
    assert client.get("/api/items/999999/quality").status_code == 404

    listing = client.get("/api/quality/reports?verdict=publish&min_total=70").json()
    assert listing["total"] == 1 and listing["items"][0]["item_id"] == item.id

    refined = client.post(f"/api/items/{item.id}/refine")
    assert refined.status_code == 200
    assert refined.json()["score"] == 80

    again = client.post(f"/api/items/{item.id}/refine")
    assert again.status_code == 409
    assert "已有草稿" in again.json()["detail"]


def test_quality_analyze_maps_unavailable_to_503(client, session, monkeypatch):
    """契约已变更（P3）：引擎不可用不再整批 503，改为 200 + aborted=true + reason。

    保留用例名与「必须传回 STUDIO_ANALYZER=llm 提示」这个断言，只是状态码从 503 改成 200。
    """

    def boom(name=None):
        raise AnalyzerUnavailable("AgentScope 未安装；改用 STUDIO_ANALYZER=llm")

    seed_item(session, url="https://x.com/a/status/9351")  # 有素材才会去初始化引擎
    monkeypatch.setattr(quality, "get_analyzer", boom)
    response = client.post("/api/quality/analyze", json={"limit": 5})
    assert response.status_code == 200
    body = response.json()
    assert body["aborted"] is True
    assert "STUDIO_ANALYZER=llm" in body["reason"]


def test_items_expose_quality_fields_and_verdict_filter(client, session, fake_engine):
    item = seed_item(session, url="https://x.com/a/status/9401")
    seed_item(session, url="https://x.com/a/status/9402")
    quality.analyze_item(session, item, analyzer=fake_engine)

    rows = client.get("/api/items?limit=10").json()["items"]
    by_id = {row["id"]: row for row in rows}
    assert by_id[item.id]["quality_total"] == 80
    assert by_id[item.id]["quality_verdict"] == "publish"

    filtered = client.get("/api/items?verdict=publish").json()
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == item.id


def test_status_reports_quality_counts(client, session, fake_engine):
    item = seed_item(session, url="https://x.com/a/status/9501")
    quality.analyze_item(session, item, analyzer=fake_engine)
    body = client.get("/api/status").json()
    assert body["quality_reports"] == 1
    assert body["quality_publish"] == 1


# ── O4：可测性与时区 ─────────────────────────────────────────


def test_snapshot_accepts_injected_now_across_local_day(session):
    """本地日界：UTC 20:00 发的帖属于本地次日，注入 now 可断言。"""
    from app.core.models import Publish
    from app.services import stats

    item = seed_item(session, status="drafted", url="https://x.com/a/status/9601")
    draft = Draft(item_id=item.id, body="正文", image_status="ready", model="t",
                  score=1.0, summary="s", reason="r", status="published",
                  created_at=datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)
    session.add(Publish(draft_id=draft.id, tweet_url="https://x.com/a/status/9601",
                        mode="live", verified=True,
                        created_at=datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)))
    session.commit()

    same_local_day = stats.snapshot(session, now=datetime(2026, 12, 3, 0, 5, tzinfo=timezone.utc))
    next_local_day = stats.snapshot(session, now=datetime(2026, 12, 3, 16, 5, tzinfo=timezone.utc))
    assert same_local_day["published_today"] == 1
    assert next_local_day["published_today"] == 0


def test_scheduler_timezone_follows_settings(monkeypatch):
    from app import scheduler as scheduler_module

    monkeypatch.setattr(settings, "timezone", "UTC")
    built = scheduler_module.build_scheduler()
    assert str(built.timezone) == "UTC"


# ── P3：引擎不可用 → aborted ─────────────────────────────────


def test_analyze_batch_aborted_when_engine_unavailable(session, monkeypatch):
    seed_item(session, url="https://x.com/a/status/9701")
    seed_item(session, url="https://x.com/a/status/9702")

    def boom(name=None):
        raise AnalyzerUnavailable("AgentScope 未安装；改用 STUDIO_ANALYZER=llm")

    monkeypatch.setattr(quality, "get_analyzer", boom)
    counts = quality.analyze_batch(session, limit=5)
    assert counts["aborted"] is True
    assert "STUDIO_ANALYZER=llm" in counts["reason"]
    assert counts["analyzed"] == 0 and counts["failed"] == 0, "不该产生 N 条 failed 噪音"


def test_analyze_batch_counts_single_model_failure_as_failed(session, monkeypatch):
    seed_item(session, url="https://x.com/a/status/9751")
    seed_item(session, url="https://x.com/a/status/9752")
    calls = {"n": 0}
    real = FakeAnalyzer()

    class Flaky(FakeAnalyzer):
        def analyze(self, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise AnalysisFailed("模型超时")
            return real.analyze(**kwargs)

    counts = quality.analyze_batch(session, limit=5, analyzer=Flaky())
    assert counts["failed"] == 1, "单条失败不该拖垮整批"
    assert counts["analyzed"] == 1
    assert counts["aborted"] is False


def test_analyze_api_exposes_aborted(client, session, monkeypatch):
    seed_item(session, url="https://x.com/a/status/9761")

    def boom(name=None):
        raise AnalyzerUnavailable("agentscope 未安装；改用 STUDIO_ANALYZER=llm")

    monkeypatch.setattr(quality, "get_analyzer", boom)
    body = client.post("/api/quality/analyze", json={"limit": 5}).json()
    assert body["aborted"] is True
    assert body["analyzed"] == 0
    assert "STUDIO_ANALYZER=llm" in body["reason"]


# ── P4：报告记录来源版本 ──────────────────────────────────────


def test_report_keeps_analyzer_and_model(client, session, fake_engine):
    item = seed_item(session, url="https://x.com/a/status/9801")
    quality.analyze_item(session, item, analyzer=fake_engine)
    row = client.get(f"/api/items/{item.id}/quality").json()
    assert row["analyzer"] == "fake"
    assert row["model"] == "fake-model", "报告要能追到是哪套引擎/模型打的分"


def test_prompts_carry_scoring_anchors():
    from app.analysis.prompts import SYSTEM_ANALYST

    for anchor in ("评分锚点", "有具体数字", "纯清单", "纯引流", "缺什么才算够"):
        assert anchor in SYSTEM_ANALYST, f"rubric 缺锚点：{anchor}"


def test_rubric_orders_list_post_below_first_hand_post(session):
    """口径用例：按 rubric 的锚点，清单搬运贴必须低于一手实测贴。

    用确定性 stub（按锚点关键词打分）验证「锚点 → 排序」这条链路成立，
    真实模型的表现另在评论里贴实测（不联网跑测试）。
    """

    class RubricStub:
        name = "rubric-stub"
        _model_name = "stub"

        def analyze(self, *, text, **_kwargs):
            score = 40
            if any(ch.isdigit() for ch in text) and ("小时" in text or "曝光" in text or "%" in text):
                score += 25
            if "实测" in text or "我" in text:
                score += 10
            if "必收藏" in text or "清单" in text or "私信" in text:
                score -= 20
            total = max(0, min(100, score))
            return QualityReport(
                virality=total, heat=total, novelty=total, audience_fit=total, risk=10,
                total=total,
                verdict="publish" if total >= 65 else ("maybe" if total >= 55 else "skip"),
                reason="stub", angle="", hook="",
            )

    list_post = seed_item(session, url="https://x.com/a/status/9811",
                          body="10 个必收藏的 AI 网站，私信领清单")
    first_hand = seed_item(session, url="https://x.com/a/status/9812",
                           body="我实测 30 天：每天 90 分钟压到 20 分钟，曝光中位数涨了 3.6 倍")

    stub = RubricStub()
    low = quality.analyze_item(session, list_post, analyzer=stub)
    high = quality.analyze_item(session, first_hand, analyzer=stub)
    assert low.total < high.total
    assert low.verdict != "publish"
