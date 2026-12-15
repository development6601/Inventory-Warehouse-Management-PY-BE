"""F2: scheduled_tasks, monthly_sales, LOW_STOCK_DIGEST event type.

Revision ID: 20261215_0018
Revises: 20261210_0017
Create Date: 2026-12-15
"""

from __future__ import annotations

from typing import Sequence, Union
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261215_0018"
down_revision: Union[str, Sequence[str], None] = "20261210_0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NOTIF_NEW = (
    "event_type IN ("
    "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK', "
    "'LOW_STOCK_DIGEST', 'ORDER_STATUS', 'ORDER_NEW', "
    "'SUPPORT_CHAT_NEW', 'SUPPORT_MESSAGE')"
)
_NOTIF_OLD = (
    "event_type IN ("
    "'STOCK_IN', 'STOCK_OUT', 'STOCK_ADJUST', 'STOCK_TRANSFER', 'LOW_STOCK', "
    "'ORDER_STATUS', 'ORDER_NEW', 'SUPPORT_CHAT_NEW', 'SUPPORT_MESSAGE')"
)


def upgrade() -> None:
    op.create_table(
        "scheduled_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("task_key", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column(
            "is_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default="idle",
        ),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("task_key", name="uq_scheduled_tasks_task_key"),
        sa.CheckConstraint(
            "interval_seconds > 0",
            name="ck_scheduled_tasks_interval_positive",
        ),
        sa.CheckConstraint(
            "status IN ('idle', 'running', 'success', 'failed')",
            name="ck_scheduled_tasks_status",
        ),
    )
    op.create_index("ix_scheduled_tasks_next_run_at", "scheduled_tasks", ["next_run_at"])

    op.create_table(
        "monthly_sales",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sku", sa.String(100), nullable=False),
        sa.Column("product_name", sa.String(255), nullable=False),
        sa.Column("unit_code", sa.String(10), nullable=False),
        sa.Column("quantity_sold", sa.Numeric(14, 3), nullable=False),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("period", "sku", name="uq_monthly_sales_period_sku"),
    )
    op.create_index("ix_monthly_sales_period", "monthly_sales", ["period"])
    op.create_index("ix_monthly_sales_product_id", "monthly_sales", ["product_id"])

    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        _NOTIF_NEW,
    )

    for key, name, interval in (
        ("hold_expiry", "Unpaid order hold expiry", 900),
        ("low_stock_digest", "Daily low-stock digest", 86400),
        ("support_notify_cleanup", "Support notification cleanup", 86400),
        ("monthly_sales_aggregate", "Monthly sales aggregation", 86400),
    ):
        op.execute(
            sa.text(
                """
                INSERT INTO scheduled_tasks (
                    id, task_key, display_name, interval_seconds,
                    is_enabled, status, next_run_at, created_at, updated_at
                ) VALUES (
                    CAST(:id AS uuid), :task_key, :display_name, :interval_seconds,
                    true, 'idle', now(), now(), now()
                )
                """
            ).bindparams(
                id=str(uuid4()),
                task_key=key,
                display_name=name,
                interval_seconds=interval,
            )
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notifications WHERE event_type = 'LOW_STOCK_DIGEST'"
    )
    op.drop_constraint("ck_notifications_event_type", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_event_type",
        "notifications",
        _NOTIF_OLD,
    )
    op.drop_index("ix_monthly_sales_product_id", table_name="monthly_sales")
    op.drop_index("ix_monthly_sales_period", table_name="monthly_sales")
    op.drop_table("monthly_sales")
    op.drop_index("ix_scheduled_tasks_next_run_at", table_name="scheduled_tasks")
    op.drop_table("scheduled_tasks")
