"""rbac — app_user / app_role / app_user_role / audit_log

Revision ID: 0002_rbac
Revises: 0001_baseline
Create Date: 2026-05-28
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002_rbac"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ["app_user", "app_role", "app_user_role", "audit_log"]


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
