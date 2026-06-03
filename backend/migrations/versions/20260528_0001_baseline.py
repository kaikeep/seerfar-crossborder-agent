"""baseline — 17 张表初始 schema (镜像 init_schema.sql + 5-28 迁移列)

Revision ID: 0001_baseline
Revises:
Create Date: 2026-05-28

策略: 直接用 db.models.metadata.create_all 建全部表, 保持 models.py 为单一真源。
后续 schema 变更走 `alembic revision --autogenerate` 产出增量 op。

对已存在的库 (现有 sqlite), 用 `alembic stamp 0001_baseline` 标记为已应用, 不重复建表。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from db.models import metadata
    metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    from db.models import metadata
    metadata.drop_all(bind=op.get_bind())
