"""initial schema from existing models

Revision ID: 0001_initial
Revises: 
Create Date: 2026-03-12

This is the baseline migration generated from the existing SQLAlchemy
models in app/models/database.py. All future schema changes must be
captured in new Alembic revisions — never use Base.metadata.create_all()
in production after this point.

To apply:
    alembic upgrade head

To generate the next migration after changing models:
    alembic revision --autogenerate -m "describe_your_change"
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '0001_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── users ──────────────────────────────────────────────────────────────────
    op.create_table(
        'users',
        sa.Column('id',              sa.Integer(),                           nullable=False),
        sa.Column('username',        sa.String(length=64),                   nullable=False),
        sa.Column('hashed_password', sa.String(),                            nullable=False),
        sa.Column('is_active',       sa.Boolean(),        server_default='true',  nullable=False),
        sa.Column('is_admin',        sa.Boolean(),        server_default='false', nullable=False),
        sa.Column('created_at',      sa.DateTime(timezone=True),             nullable=True),
        sa.Column('last_login',      sa.DateTime(timezone=True),             nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_users_id',       'users', ['id'],       unique=False)
    op.create_index('ix_users_username', 'users', ['username'], unique=True)

    # ── sources ────────────────────────────────────────────────────────────────
    op.create_table(
        'sources',
        sa.Column('id',          sa.Integer(),                  nullable=False),
        sa.Column('name',        sa.String(),                   nullable=False),
        sa.Column('source_type', sa.String(),                   nullable=False),
        sa.Column('file_path',   sa.String(),                   nullable=True),
        sa.Column('schema_info', sa.JSON(),                     nullable=True),
        sa.Column('meta_data',   sa.JSON(),                     nullable=True),
        sa.Column('is_active',   sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at',  sa.DateTime(timezone=True),   nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_sources_id',   'sources', ['id'],   unique=False)
    op.create_index('ix_sources_name', 'sources', ['name'], unique=True)

    # ── alerts ─────────────────────────────────────────────────────────────────
    op.create_table(
        'alerts',
        sa.Column('id',               sa.Integer(),                  nullable=False),
        sa.Column('title',            sa.String(),                   nullable=False),
        sa.Column('description',      sa.Text(),                     nullable=True),
        sa.Column('severity',         sa.String(),   server_default='medium', nullable=True),
        sa.Column('alert_type',       sa.String(),   server_default='info',   nullable=True),
        sa.Column('source_id',        sa.Integer(),                  nullable=True),
        sa.Column('is_acknowledged',  sa.Boolean(),  server_default='false',  nullable=True),
        sa.Column('created_at',       sa.DateTime(timezone=True),    nullable=True),
        sa.Column('alert_metadata',   sa.JSON(),                     nullable=True),
        sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_alerts_id', 'alerts', ['id'], unique=False)

    # ── queries ────────────────────────────────────────────────────────────────
    op.create_table(
        'queries',
        sa.Column('id',               sa.Integer(),  nullable=False),
        sa.Column('user_query',       sa.String(),   nullable=False),
        sa.Column('processed_query',  sa.String(),   nullable=True),
        sa.Column('result',           sa.Text(),     nullable=True),
        sa.Column('confidence_score', sa.Float(),    server_default='0.7', nullable=True),
        sa.Column('execution_time',   sa.Float(),    server_default='0.0', nullable=True),
        sa.Column('created_at',       sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_queries_id',         'queries', ['id'],         unique=False)
    op.create_index('ix_queries_created_at', 'queries', ['created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_queries_created_at', table_name='queries')
    op.drop_index('ix_queries_id',         table_name='queries')
    op.drop_table('queries')

    op.drop_index('ix_alerts_id', table_name='alerts')
    op.drop_table('alerts')

    op.drop_index('ix_sources_name', table_name='sources')
    op.drop_index('ix_sources_id',   table_name='sources')
    op.drop_table('sources')

    op.drop_index('ix_users_username', table_name='users')
    op.drop_index('ix_users_id',       table_name='users')
    op.drop_table('users')
