"""ozon_publish — ozon_publish_task (Step 8 Ozon 上架接入)

Revision ID: 0005_ozon_publish
Revises: 0004_agent_memory
Create Date: 2026-06-01
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0005_ozon_publish"
down_revision: Union[str, None] = "0004_agent_memory"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ["ozon_publish_task"]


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
