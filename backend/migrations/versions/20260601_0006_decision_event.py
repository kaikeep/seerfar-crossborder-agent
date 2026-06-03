"""decision_event — ML 决策事件（Phase 0 特征快照）

Revision ID: 0006_decision_event
Revises: 0005_ozon_publish
Create Date: 2026-06-01
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0006_decision_event"
down_revision: Union[str, None] = "0005_ozon_publish"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ["decision_event"]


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
