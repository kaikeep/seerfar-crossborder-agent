"""agent_memory — Agent 长期记忆层

Revision ID: 0004_agent_memory
Revises: 0003_fulfillment
Create Date: 2026-05-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0004_agent_memory"
down_revision: Union[str, None] = "0003_fulfillment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ["agent_memory"]


def upgrade() -> None:
    from db.models import metadata
    bind = op.get_bind()
    tables = [metadata.tables[t] for t in _TABLES]
    metadata.create_all(bind=bind, tables=tables)


def downgrade() -> None:
    from db.models import metadata
    bind = op.get_bind()
    tables = [metadata.tables[t] for t in _TABLES]
    metadata.drop_all(bind=bind, tables=tables)
