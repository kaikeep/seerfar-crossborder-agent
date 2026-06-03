"""decision_event OPE 字段 — slate_id / propensity / is_exploration / policy_version

Revision ID: 0007_decision_ope_cols
Revises: 0006_decision_event
Create Date: 2026-06-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_decision_ope_cols"
down_revision: Union[str, None] = "0006_decision_event"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLS = [
    ("slate_id", sa.Text()),
    ("propensity", sa.Float()),
    ("is_exploration", sa.Integer()),
    ("policy_version", sa.Text()),
]


def upgrade() -> None:
    for name, type_ in _COLS:
        op.add_column("decision_event", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLS):
        op.drop_column("decision_event", name)
