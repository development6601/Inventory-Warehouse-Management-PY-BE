"""Ensure ORDER_STATUS and ORDER_NEW are allowed on notifications.

Revision ID: 20261210_0015
Revises: 20261210_0014
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20261210_0015"
down_revision: Union[str, Sequence[str], None] = "20261210_0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        "event_type IN ("
        "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK', "
        "'ORDER_STATUS', 'ORDER_NEW')",
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notifications WHERE event_type IN ('ORDER_STATUS', 'ORDER_NEW')"
    )
    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        "event_type IN ("
        "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK')",
    )
