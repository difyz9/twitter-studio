"""质量分析编排：评分 → 落报告 → 回填素材 → 二次加工出稿。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..analysis import AnalysisFailed, AnalyzerUnavailable, get_analyzer
from ..analysis.schemas import QualityReport
from ..core.config import settings
from ..core.logging import get_logger
from ..core.models import Draft, Item, QualityReportRow
from . import compose

log = get_logger("services.quality")


class QualityRejected(RuntimeError):
    """不满足加工条件（无报告 / 裁决不是 publish / 分数不够 / 已有草稿）。"""


def _to_schema(row: QualityReportRow) -> QualityReport:
    return QualityReport(
        virality=row.virality, heat=row.heat, novelty=row.novelty,
        audience_fit=row.audience_fit, risk=row.risk, total=row.total,
        verdict=row.verdict, reason=row.reason, angle=row.angle, hook=row.hook,
    )


def report_for(session: Session, item_id: int) -> QualityReportRow | None:
    return session.scalar(select(QualityReportRow).where(QualityReportRow.item_id == item_id))


def analyze_item(session: Session, item: Item, analyzer=None, force: bool = False) -> QualityReport:
    """幂等：已有报告且 not force 直接返回；失败也留一行（带 error）便于排查。"""
    existing = report_for(session, item.id)
    if existing is not None and not force:
        return _to_schema(existing)

    engine = analyzer or get_analyzer()
    row = existing or QualityReportRow(item_id=item.id)
    try:
        report = engine.analyze(author=item.author, text=item.body, metrics=item.metrics or {})
    except Exception as exc:  # noqa: BLE001 - 写库后原样抛出，调用方决定 503/502
        row.error = str(exc)[:500]
        row.analyzer = getattr(engine, "name", "")
        row.model = getattr(engine, "_model_name", "") or getattr(engine, "name", "")
        row.created_at = datetime.now(timezone.utc)
        session.add(row)
        session.commit()
        raise

    row.virality = report.virality
    row.heat = report.heat
    row.novelty = report.novelty
    row.audience_fit = report.audience_fit
    row.risk = report.risk
    row.total = report.total
    row.verdict = report.verdict
    row.reason = report.reason
    row.angle = report.angle
    row.hook = report.hook
    row.analyzer = getattr(engine, "name", "")
    row.model = getattr(engine, "_model_name", "") or getattr(engine, "name", "")
    row.error = ""
    row.created_at = datetime.now(timezone.utc)
    session.add(row)

    item.quality_total = float(report.total)
    item.quality_verdict = report.verdict
    session.commit()
    return report


def analyze_batch(session: Session, limit: int = 10, force: bool = False,
                  analyzer=None) -> dict:
    """只取 status='new' 且还没有报告的素材。

    引擎不可用（没装 agentscope / 配置错）→ 整批标 `aborted`，不产生 N 条 failed 噪音；
    单条模型失败（超时、解析不出来）→ 记 failed，继续下一条。
    """
    stmt = select(Item).where(Item.status == "new")
    if not force:
        stmt = stmt.where(~Item.id.in_(select(QualityReportRow.item_id)))
    items = list(session.scalars(stmt.order_by(Item.id.asc()).limit(limit)))
    counts = {"analyzed": 0, "publish": 0, "maybe": 0, "skip": 0, "failed": 0,
              "aborted": False, "reason": ""}
    engine = analyzer
    for item in items:
        try:
            engine = engine or get_analyzer()
            report = analyze_item(session, item, analyzer=engine, force=force)
        except AnalyzerUnavailable as exc:
            counts["aborted"] = True
            counts["reason"] = str(exc)
            log.warning("分析引擎不可用，整批中止：%s", exc)
            return counts
        except Exception as exc:  # noqa: BLE001 - 含 AnalysisFailed：单条失败不拖垮整批
            counts["failed"] += 1
            log.warning("素材 #%s 分析失败：%s", item.id, exc)
            continue
        counts["analyzed"] += 1
        counts[report.verdict] = counts.get(report.verdict, 0) + 1
    return counts


def refine(session: Session, item_id: int, force: bool = False, analyzer=None) -> Draft:
    """二次加工：仅 verdict=publish 且 total >= min_total；复用 compose 的落稿逻辑。"""
    item = session.get(Item, item_id)
    if item is None:
        raise LookupError(f"item {item_id} 不存在")
    row = report_for(session, item_id)
    if row is None or row.error:
        raise QualityRejected("该素材还没有质量报告，先分析")
    if row.verdict != "publish":
        raise QualityRejected(f"裁决是 {row.verdict}，只有 publish 才允许二次加工")
    if row.total < settings.analyze_min_total:
        raise QualityRejected(
            f"总分 {row.total} 低于阈值 {settings.analyze_min_total}，不自动加工"
        )
    existing = session.scalar(select(Draft).where(Draft.item_id == item_id))
    if existing is not None and not force:
        raise QualityRejected("该素材已有草稿")

    engine = analyzer or get_analyzer()
    edited = engine.edit(text=item.body, angle=row.angle, hook=row.hook)
    return compose.persist_draft(
        session, item, edited.body,
        model=getattr(engine, "_model_name", "") or getattr(engine, "name", ""),
        score=float(row.total),
        reason=row.reason[:200],
    )


def list_reports(session: Session, verdict: str | None = None, min_total: int | None = None,
                 limit: int = 50, offset: int = 0) -> tuple[int, list[QualityReportRow]]:
    conditions = []
    if verdict:
        conditions.append(QualityReportRow.verdict == verdict)
    if min_total is not None:
        conditions.append(QualityReportRow.total >= min_total)
    total = int(session.scalar(
        select(func.count()).select_from(QualityReportRow).where(*conditions)
    ) or 0)
    rows = list(session.scalars(
        select(QualityReportRow).where(*conditions)
        .order_by(QualityReportRow.total.desc(), QualityReportRow.id.desc())
        .offset(offset).limit(limit)
    ))
    return total, rows


def snapshot_counts(session: Session) -> dict:
    return {
        "quality_reports": int(session.scalar(
            select(func.count()).select_from(QualityReportRow)
        ) or 0),
        "quality_publish": int(session.scalar(
            select(func.count()).select_from(QualityReportRow)
            .where(QualityReportRow.verdict == "publish")
        ) or 0),
    }
