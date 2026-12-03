"""迁移用例：造真正的老库（裸 SQL），验证 init_db 能补齐、可重复、ORM 一致。

背景：`_migrate_sqlite` 原来是 dict-of-dict，`"items"` 写了两次 → 后者覆盖前者，
老库永远补不上 quality_*，线上 /api/items 500。这里用老 schema 直接钉住。
"""

from sqlalchemy import select

from app.core import models
from app.core.db import engine, init_db

LEGACY_ITEMS = """
CREATE TABLE items (
    id INTEGER NOT NULL PRIMARY KEY,
    source VARCHAR(32) NOT NULL,
    source_url VARCHAR(512) NOT NULL UNIQUE,
    author VARCHAR(128) NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    metrics JSON NOT NULL DEFAULT '{}',
    media JSON NOT NULL DEFAULT '[]',
    published_at DATETIME,
    first_seen_at DATETIME NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'new',
    query VARCHAR(200) NOT NULL DEFAULT ''
)
"""

LEGACY_PUBLISHES = """
CREATE TABLE publishes (
    id INTEGER NOT NULL PRIMARY KEY,
    draft_id INTEGER,
    tweet_url VARCHAR(512) NOT NULL DEFAULT '',
    mode VARCHAR(16) NOT NULL DEFAULT 'dry-run',
    created_at DATETIME NOT NULL
)
"""

LEGACY_TOPIC_CANDIDATES = """
CREATE TABLE topic_candidates (
    id INTEGER NOT NULL PRIMARY KEY,
    topic_id INTEGER,
    item_id INTEGER,
    score FLOAT NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    stance VARCHAR(32) NOT NULL DEFAULT '',
    planned_at DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'planned'
)
"""


def legacy_db():
    """把测试库退回老 schema（三张关键表缺列）。"""
    models.Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(LEGACY_ITEMS)
        conn.exec_driver_sql(LEGACY_PUBLISHES)
        conn.exec_driver_sql(LEGACY_TOPIC_CANDIDATES)


def columns(table: str) -> list[str]:
    with engine.begin() as conn:
        return [row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()]


def test_legacy_items_gains_quality_columns():
    legacy_db()
    assert "quality_total" not in columns("items")

    init_db()

    cols = columns("items")
    assert "quality_total" in cols
    assert "quality_verdict" in cols
    for name in ("quality_total", "quality_verdict", "query"):
        assert cols.count(name) == 1, f"{name} 重复出现：{cols}"


def test_legacy_publishes_and_candidates_gain_columns():
    legacy_db()
    init_db()

    assert "verified" in columns("publishes")
    candidates = columns("topic_candidates")
    for name in ("explore_slot", "used_at", "superseded_at"):
        assert name in candidates
        assert candidates.count(name) == 1


def test_init_db_is_idempotent_on_legacy_db():
    legacy_db()
    init_db()
    first = {t: columns(t) for t in ("items", "publishes", "topic_candidates")}

    init_db()  # 第二次不该抛，也不该重复加列

    second = {t: columns(t) for t in ("items", "publishes", "topic_candidates")}
    assert first == second


def test_orm_round_trip_after_migration(session):
    """迁移后 ORM 写入/读取要能过：列的顺序和默认值都得跟模型对得上。"""
    legacy_db()
    init_db()

    item = models.Item(
        source="search",
        source_url="https://x.com/a/status/7777",
        author="legacy",
        body="老库迁移后写入",
        metrics={"views": 10},
        media=[],
        status="new",
        first_seen_at=models.utcnow(),
    )
    session.add(item)
    session.commit()

    loaded = session.scalar(select(models.Item).where(models.Item.source_url.endswith("7777")))
    assert loaded is not None
    assert loaded.body == "老库迁移后写入"
    assert loaded.quality_total is None
    assert loaded.quality_verdict == ""


def test_additions_has_no_duplicate_declaration():
    from app.core.db import ADDITIONS

    keys = [(table, column) for table, column, _ in ADDITIONS]
    assert len(keys) == len(set(keys)), "ADDITIONS 里不能重复声明同一列（同名 key 静默覆盖就是这么来的）"
