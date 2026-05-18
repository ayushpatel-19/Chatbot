# """
# database.py — SQLAlchemy models + DB init
# """
# from sqlalchemy import (
#     create_engine, Column, Integer, String,
#     Boolean, Float, DateTime, JSON, Text
# )
# from sqlalchemy.ext.declarative import declarative_base
# from sqlalchemy.orm import sessionmaker
# from app.config import settings
# from datetime import datetime

# engine = create_engine(
#     settings.DATABASE_URL,
#     pool_pre_ping=True,
#     pool_size=10,
#     max_overflow=20
# )

# SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
# Base = declarative_base()


# class DataSource(Base):
#     __tablename__ = "sources"

#     id          = Column(Integer, primary_key=True, index=True)
#     name        = Column(String, unique=True, index=True)
#     source_type = Column(String)
#     file_path   = Column(String, nullable=True)
#     schema_info = Column(JSON, nullable=True)
#     meta_data   = Column(JSON, nullable=True)
#     is_active   = Column(Boolean, default=True)
#     created_at  = Column(DateTime, default=datetime.utcnow)


# class Alert(Base):
#     __tablename__ = "alerts"

#     id             = Column(Integer, primary_key=True, index=True)
#     title          = Column(String)
#     description    = Column(Text)
#     severity       = Column(String, default="medium")
#     alert_type     = Column(String, default="info")
#     source_id      = Column(Integer, nullable=True)
#     is_acknowledged = Column(Boolean, default=False)
#     created_at     = Column(DateTime, default=datetime.utcnow)
#     alert_metadata = Column(JSON, nullable=True)   # 'metadata' is reserved by SQLAlchemy


# class Query(Base):
#     __tablename__ = "queries"

#     id               = Column(Integer, primary_key=True, index=True)
#     user_query       = Column(String)
#     processed_query  = Column(String, nullable=True)
#     result           = Column(Text, nullable=True)
#     confidence_score = Column(Float, default=0.7)
#     execution_time   = Column(Float, default=0.0)
#     created_at       = Column(DateTime, default=datetime.utcnow)


# def init_db():
#     Base.metadata.create_all(bind=engine)


"""
database.py — SQLAlchemy Models + DB Init
==========================================
FIX 1: SQLite pool_size / max_overflow crash — SQLite doesn't support
        connection pooling. These args are now only passed for non-SQLite URLs.
FIX 2: Added proper ForeignKey between Alert and DataSource.
FIX 3: datetime.utcnow() replaced with datetime.now(UTC) (utcnow is deprecated).
FIX 4: Added index on Query.created_at for analytics range queries.
"""

from datetime import datetime, timezone
from sqlalchemy import (
    create_engine, Column, Integer, String,
    Boolean, Float, DateTime, JSON, Text, ForeignKey, Index,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship

from app.config import settings

# ── Engine ─────────────────────────────────────────────────────────────────────
# FIX: SQLite does not support pool_size / max_overflow.
#      Only pass those kwargs for real databases (PostgreSQL, MySQL, etc.).
_is_sqlite = settings.DATABASE_URL.startswith("sqlite")

_engine_kwargs = {"pool_pre_ping": True}
if not _is_sqlite:
    _engine_kwargs["pool_size"]    = 10
    _engine_kwargs["max_overflow"] = 20

engine       = create_engine(settings.DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base         = declarative_base()


def _now() -> datetime:
    """Current time in UTC (replaces deprecated datetime.utcnow())."""
    return datetime.now(timezone.utc)


# ── Models ─────────────────────────────────────────────────────────────────────

class User(Base):
    """
    Application users — replaces the old single hardcoded admin bootstrap user.
    On first startup, init_db() creates a default admin if no users exist.
    Credentials are set via ADMIN_USERNAME / ADMIN_PASSWORD env vars.
    """
    __tablename__ = "users"

    id              = Column(Integer, primary_key=True, index=True)
    username        = Column(String(64), unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    is_active       = Column(Boolean, default=True, nullable=False)
    is_admin        = Column(Boolean, default=False, nullable=False)
    created_at      = Column(DateTime(timezone=True), default=_now)
    last_login      = Column(DateTime(timezone=True), nullable=True)


class DataSource(Base):
    __tablename__ = "sources"

    id          = Column(Integer, primary_key=True, index=True)
    name        = Column(String, unique=True, index=True, nullable=False)
    source_type = Column(String, nullable=False)
    file_path   = Column(String, nullable=True)
    schema_info = Column(JSON, nullable=True)
    meta_data   = Column(JSON, nullable=True)
    is_active   = Column(Boolean, default=True, nullable=False)
    created_at  = Column(DateTime(timezone=True), default=_now)

    # Relationship — one source can have many alerts
    alerts = relationship("Alert", back_populates="source", cascade="all, delete-orphan")


class Alert(Base):
    __tablename__ = "alerts"

    id               = Column(Integer, primary_key=True, index=True)
    title            = Column(String, nullable=False)
    description      = Column(Text)
    severity         = Column(String, default="medium")
    alert_type       = Column(String, default="info")
    # FIX: proper FK instead of a bare Integer that could reference nothing
    source_id        = Column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    is_acknowledged  = Column(Boolean, default=False)
    created_at       = Column(DateTime(timezone=True), default=_now)
    alert_metadata   = Column(JSON, nullable=True)

    source = relationship("DataSource", back_populates="alerts")


class Query(Base):
    __tablename__ = "queries"

    id               = Column(Integer, primary_key=True, index=True)
    user_query       = Column(String, nullable=False)
    processed_query  = Column(String, nullable=True)
    result           = Column(Text, nullable=True)
    confidence_score = Column(Float, default=0.7)
    execution_time   = Column(Float, default=0.0)
    created_at       = Column(DateTime(timezone=True), default=_now)

    # FIX: index on created_at so analytics range queries don't full-scan
    __table_args__ = (
        Index("ix_queries_created_at", "created_at"),
    )


# ── DB init ────────────────────────────────────────────────────────────────────

def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    _seed_admin()


def _seed_admin() -> None:
    """
    Create the first admin user from env vars if no users exist yet.

    This runs on every startup but is a no-op after the first run.
    To set credentials, add to .env:
        ADMIN_USERNAME=admin
        ADMIN_PASSWORD=<a strong password>

    After the first login, create additional users via POST /api/auth/register
    and delete or deactivate this bootstrap account.
    """
    import os
    import bcrypt as _bcrypt

    db = SessionLocal()
    try:
        if db.query(User).count() > 0:
            return  # users already exist — nothing to do

        username = os.environ.get("ADMIN_USERNAME", "admin")
        password = os.environ.get("ADMIN_PASSWORD", "")

        if not password:
            import logging
            logging.getLogger(__name__).warning(
                "⚠️  No ADMIN_PASSWORD set — skipping bootstrap admin creation. "
                "Set ADMIN_PASSWORD in .env before first use."
            )
            return

        # #96 — Enforce minimum password length and warn on guessable username
        import logging as _log96
        _log = _log96.getLogger(__name__)
        if len(password) < 8:
            _log.error(
                "❌ ADMIN_PASSWORD must be at least 8 characters. "
                "Bootstrap admin NOT created. Set a stronger password in .env."
            )
            return
        if username == "admin":
            _log.warning(
                "⚠️  ADMIN_USERNAME is set to the default 'admin'. "
                "This is trivially guessable — set a unique username in .env."
            )

        hashed = _bcrypt.hashpw(password.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")
        admin = User(username=username, hashed_password=hashed, is_admin=True)
        db.add(admin)
        db.commit()
        import logging
        logging.getLogger(__name__).info(
            f"✅ Bootstrap admin user '{username}' created. "
            "Change the password after first login."
        )
    finally:
        db.close()


# ── Session dependency (FastAPI) ───────────────────────────────────────────────

def get_db():
    """
    FastAPI dependency that yields a DB session and always closes it.
    Usage:
        @router.get("/sources")
        def list_sources(db: Session = Depends(get_db)):
            ...
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()