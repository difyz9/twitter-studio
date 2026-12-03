"""数据库引擎与会话。默认 SQLite（data/studio.db），可切 Postgres。"""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

if settings.sqlalchemy_url.startswith("sqlite"):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    _connect_args = {"check_same_thread": False}
else:
    _connect_args = {}

engine = create_engine(
    settings.sqlalchemy_url,
    connect_args=_connect_args,
    pool_pre_ping=not settings.sqlalchemy_url.startswith("sqlite"),
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：每个请求一个会话。"""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def init_db() -> None:
    from . import models

    models.Base.metadata.create_all(engine)
    _migrate_sqlite()


# (表, 列, DDL) 逐条列出。**故意用 list of tuple 而不是 dict-of-dict**：
# 之前 `{"items": {...quality...}, "items": {...query...}}` 同名 key 后者覆盖前者，
# 老库永远补不上 quality_total / quality_verdict（线上 500 的根因）。
# 重复的同名列现在会在下面的自检里直接报错，而不是被静默吞掉。
ADDITIONS: list[tuple[str, str, str]] = [
    ("publishes", "verified", "BOOLEAN NOT NULL DEFAULT 1"),
    ("items", "query", "VARCHAR(200) NOT NULL DEFAULT ''"),
    ("items", "media_local", "JSON"),
    ("items", "quality_total", "FLOAT"),
    ("items", "quality_verdict", "VARCHAR(16) NOT NULL DEFAULT ''"),
    ("topic_candidates", "explore_slot", "BOOLEAN NOT NULL DEFAULT 0"),
    ("topic_candidates", "used_at", "TIMESTAMP"),
    ("topic_candidates", "superseded_at", "TIMESTAMP"),
    ("distributions", "title", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("distributions", "tags", "JSON NOT NULL DEFAULT '[]'"),
    ("drafts", "style", "VARCHAR(16) NOT NULL DEFAULT ''"),
    ("distributions", "payload", "JSON NOT NULL DEFAULT '{}'"),
    ("distributions", "not_before", "TIMESTAMP"),
]


def _migrate_sqlite() -> None:
    """轻量迁移：老库缺列时补列。幂等，重复调用不报错。"""
    if not engine.url.get_backend_name().startswith("sqlite"):
        from .logging import get_logger

        get_logger("db").info(
            "非 SQLite 后端：自动补列不执行，请手动确认 schema"
            "（Postgres 需 ALTER TABLE publishes ADD COLUMN verified BOOLEAN;"
            " items ADD COLUMN quality_total FLOAT, quality_verdict VARCHAR(16) NOT NULL DEFAULT '';）"
        )
        return

    seen: set[tuple[str, str]] = set()
    for table, column, _ddl in ADDITIONS:
        if (table, column) in seen:
            raise RuntimeError(f"ADDITIONS 里重复声明了 {table}.{column}")
        seen.add((table, column))

    with engine.begin() as conn:
        existing_by_table: dict[str, set[str]] = {}
        for table, column, ddl in ADDITIONS:
            if table not in existing_by_table:
                existing_by_table[table] = {
                    row[1]
                    for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
                }
            existing = existing_by_table[table]
            if not existing:
                continue  # 表还不存在：create_all 已经按新 schema 建好
            if column not in existing:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                existing.add(column)
