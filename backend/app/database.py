"""SQLite 引擎 / 会话。引擎可在测试中通过 configure_engine 切换到临时库。"""
import os
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app import config


class Base(DeclarativeBase):
    pass


SessionLocal = sessionmaker(autoflush=False, autocommit=False, future=True)
_engine = None


def _build_engine(db_path: str):
    if "://" not in db_path:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{db_path}"
        engine = create_engine(url, connect_args={"check_same_thread": False}, future=True)
    else:
        engine = create_engine(db_path, future=True)

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # 驱动回调
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=8000")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    return engine


def configure_engine(db_path: str | None = None):
    """（重新）配置全局引擎，测试与演示脚本使用。"""
    global _engine
    if _engine is not None:
        try:
            _engine.dispose()
        except Exception:
            pass
    path = db_path or os.environ.get("JOURNAL_DB_PATH", config.DB_PATH)
    _engine = _build_engine(path)
    SessionLocal.configure(bind=_engine)
    return _engine


def get_engine():
    if _engine is None:
        configure_engine()
    return _engine


def _add_missing_columns(engine):
    """轻量迁移：为旧库补齐新增列（create_all 不会给既有表加列）。

    仅覆盖本次跨刊转投特性引入的增量列；SQLite ADD COLUMN 对已有数据安全。
    """
    insp = __import__("sqlalchemy").inspect(engine)
    existing = set(insp.get_table_names())
    wanted = {
        "users": [("journal_id", "INTEGER")],
        "manuscripts": [
            ("journal_id", "INTEGER"),
            ("work_ref", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("origin_code", "VARCHAR(32) DEFAULT ''"),
            ("origin_journal_id", "INTEGER"),
            ("origin_transfer_id", "INTEGER"),
        ],
    }
    with engine.begin() as conn:
        for table, cols in wanted.items():
            if table not in existing:
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db():
    get_engine()
    from app import models  # noqa: F401  确保模型已注册
    Base.metadata.create_all(_engine)
    _add_missing_columns(_engine)
    _backfill_legacy_journal_links()


def _backfill_legacy_journal_links():
    """旧数据缺 work_ref / journal_id 时回填，保证转投不变量可用。"""
    from app.models import Journal, Manuscript
    session = SessionLocal()
    try:
        first_journal = session.query(Journal).order_by(Journal.id).first()
        jid = first_journal.id if first_journal else None
        for m in session.query(Manuscript).all():
            if not m.work_ref:
                m.work_ref = f"W-{m.id}"
            if m.journal_id is None and jid is not None:
                m.journal_id = jid
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
