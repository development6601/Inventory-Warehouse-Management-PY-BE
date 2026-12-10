"""Allow SUPPORT_CHAT_NEW and SUPPORT_MESSAGE on notifications.event_type.

Revision ID: 20261210_0017
Revises: 20261210_0016
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20261210_0017"
down_revision: Union[str, Sequence[str], None] = "20261210_0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW = (
    "event_type IN ("
    "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK', "
    "'ORDER_STATUS', 'ORDER_NEW', 'SUPPORT_CHAT_NEW', 'SUPPORT_MESSAGE')"
)
_OLD = (
    "event_type IN ("
    "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK', "
    "'ORDER_STATUS', 'ORDER_NEW')"
)


def upgrade() -> None:
    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        _NEW,
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notifications WHERE event_type IN "
        "('SUPPORT_CHAT_NEW', 'SUPPORT_MESSAGE')"
    )
    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        _OLD,
    )
