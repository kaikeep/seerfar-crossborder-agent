"""fulfillment — sales_order / shipment / inventory_item (Step 9 履约层)

Revision ID: 0003_fulfillment
Revises: 0002_rbac
Create Date: 2026-05-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003_fulfillment"
down_revision: Union[str, None] = "0002_rbac"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ["sales_order", "shipment", "inventory_item"]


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
