"""轻量迁移：老库缺 publishes.verified 时补列，且只补一次。"""

from app.core.db import engine, init_db


def _columns(conn) -> list[str]:
    return [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(publishes)").fetchall()]


def test_verified_column_added_once_to_legacy_table():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS publishes")
        conn.exec_driver_sql(
            "CREATE TABLE publishes ("
            " id INTEGER PRIMARY KEY,"
            " draft_id INTEGER,"
            " tweet_url VARCHAR(512),"
            " mode VARCHAR(16),"
            " created_at DATETIME)"
        )
        assert "verified" not in _columns(conn)

    init_db()
    init_db()  # 幂等：第二次不能再加一列

    with engine.begin() as conn:
        columns = _columns(conn)
    assert columns.count("verified") == 1


def test_init_db_on_current_schema_is_noop():
    init_db()
    with engine.begin() as conn:
        columns = _columns(conn)
    assert columns.count("verified") == 1


def test_items_query_column_added_once():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS items")
        conn.exec_driver_sql(
            "CREATE TABLE items ("
            " id INTEGER PRIMARY KEY, source VARCHAR(32), source_url VARCHAR(512),"
            " author VARCHAR(128), body TEXT, metrics JSON, media JSON,"
            " published_at DATETIME, first_seen_at DATETIME, status VARCHAR(32))"
        )
        cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(items)").fetchall()]
        assert "query" not in cols

    init_db()
    init_db()

    with engine.begin() as conn:
        cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(items)").fetchall()]
    assert cols.count("query") == 1
