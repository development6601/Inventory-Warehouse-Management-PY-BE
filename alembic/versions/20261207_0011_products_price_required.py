"""Make products.price required (NOT NULL).

Revision ID: 20261207_0011
Revises: 20261207_0010
Create Date: 2026-12-07
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0011"
down_revision: Union[str, Sequence[str], None] = "20261207_0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Backfill any legacy null prices so NOT NULL can be applied.
    op.execute(sa.text("UPDATE products SET price = 0 WHERE price IS NULL"))
    op.drop_constraint("ck_products_price", "products", type_="check")
    op.alter_column(
        "products",
        "price",
        existing_type=sa.Numeric(14, 2),
        nullable=False,
    )
    op.create_check_constraint(
        "ck_products_price",
        "products",
        "price >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_products_price", "products", type_="check")
    op.alter_column(
        "products",
        "price",
        existing_type=sa.Numeric(14, 2),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_products_price",
        "products",
        "price IS NULL OR price >= 0",
    )
