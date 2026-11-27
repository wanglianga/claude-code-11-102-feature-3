from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schemas(retries: int = 20, delay_seconds: float = 1.0) -> None:
    import time

    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with engine.begin() as conn:
                conn.execute(text("CREATE SCHEMA IF NOT EXISTS identity"))
                conn.execute(text("CREATE SCHEMA IF NOT EXISTS review"))
            return
        except Exception as exc:  # pragma: no cover - depends on infra availability
            last_error = exc
            time.sleep(delay_seconds)
    raise RuntimeError("数据库不可用，无法初始化结构") from last_error


def create_tables() -> None:
    ensure_schemas()
    # Import models so they are registered on the metadata.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_additive_columns()


def _ensure_additive_columns() -> None:
    """Idempotent additive migrations for volumes created by the 0-1 baseline.

    ``create_all`` creates missing tables but never alters existing ones, so
    columns introduced by the rule-change feature are added here when absent.
    Fresh databases already have them and every statement is a no-op.
    """
    statements = (
        "ALTER TABLE review.tasks ADD COLUMN IF NOT EXISTS rule_change_id INTEGER",
        "ALTER TABLE review.submission_items ADD COLUMN IF NOT EXISTS item_status VARCHAR(20) NOT NULL DEFAULT 'VALID'",
        "ALTER TABLE review.submission_items ADD COLUMN IF NOT EXISTS findings JSONB",
        "ALTER TABLE review.submission_items ADD COLUMN IF NOT EXISTS provenance JSONB NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE review.submission_items ADD COLUMN IF NOT EXISTS superseded_by_item_id INTEGER",
        "UPDATE review.submission_items SET item_status = 'VALID' WHERE item_status IS NULL",
    )
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def drop_tables() -> None:
    from . import models  # noqa: F401

    Base.metadata.drop_all(bind=engine)
