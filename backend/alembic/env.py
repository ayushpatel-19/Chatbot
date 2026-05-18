"""
alembic/env.py — Alembic migration environment
================================================

Reads DATABASE_URL from the environment so credentials are never
hardcoded. Imports the SQLAlchemy Base from the application models
so autogenerate can detect model changes.

Usage:
    alembic revision --autogenerate -m "add_column_foo_to_users"
    alembic upgrade head
    alembic downgrade -1
"""
import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool
from alembic import context

# Make sure the app package is importable from inside backend/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Import the metadata so autogenerate knows about our models.
# Adding new models to database.py automatically makes them visible here.
from app.models.database import Base  # noqa: E402

# Alembic Config object — gives access to values in alembic.ini
config = context.config

# Override sqlalchemy.url from the environment so we never commit credentials.
database_url = os.environ.get("DATABASE_URL")
if not database_url:
    raise RuntimeError(
        "DATABASE_URL is not set. Add it to your .env file before running Alembic."
    )
config.set_main_option("sqlalchemy.url", database_url)

# Set up Python logging from the alembic.ini [loggers] section
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode — generates SQL without a live DB
    connection. Useful for generating migration scripts to review before
    applying them (e.g. in a code review or staging environment).
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,          # detect column type changes
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Run migrations in 'online' mode — connects to the live DB and applies
    pending migrations. This is what `alembic upgrade head` runs.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
