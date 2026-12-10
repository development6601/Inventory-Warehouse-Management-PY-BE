"""support_chats and support_messages for warehouse-scoped customer chat.

Revision ID: 20261210_0016
Revises: 20261210_0015
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261210_0016"
down_revision: Union[str, Sequence[str], None] = "20261210_0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "support_chats",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "customer_id",
            "warehouse_id",
            name="uq_support_chats_customer_warehouse",
        ),
    )
    op.create_index("ix_support_chats_customer_id", "support_chats", ["customer_id"])
    op.create_index("ix_support_chats_warehouse_id", "support_chats", ["warehouse_id"])
    op.create_index(
        "ix_support_chats_last_message_at",
        "support_chats",
        ["last_message_at"],
    )

    op.create_table(
        "support_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.Uuid(), nullable=False),
        sa.Column("sender_user_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["chat_id"], ["support_chats.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sender_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_support_messages_chat_id", "support_messages", ["chat_id"])
    op.create_index(
        "ix_support_messages_sender_user_id",
        "support_messages",
        ["sender_user_id"],
    )
    op.create_index(
        "ix_support_messages_chat_created",
        "support_messages",
        ["chat_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_support_messages_chat_created", table_name="support_messages")
    op.drop_index("ix_support_messages_sender_user_id", table_name="support_messages")
    op.drop_index("ix_support_messages_chat_id", table_name="support_messages")
    op.drop_table("support_messages")
    op.drop_index("ix_support_chats_last_message_at", table_name="support_chats")
    op.drop_index("ix_support_chats_warehouse_id", table_name="support_chats")
    op.drop_index("ix_support_chats_customer_id", table_name="support_chats")
    op.drop_table("support_chats")
