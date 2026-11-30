"""products global catalog (PDF Way B)

Revision ID: 20261130_0004
Revises: 20261127_0003
Create Date: 2026-11-30

Removes warehouse_id from products and restores company-wide unique SKU.
Duplicate SKUs across warehouses are merged (oldest row kept).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_0004"
down_revision: Union[str, Sequence[str], None] = "20261127_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # Merge duplicate SKUs: keep oldest product per lower(sku), drop the rest.
    dup_skus = conn.execute(
        sa.text(
            """
            SELECT lower(sku) AS sku_key
            FROM products
            GROUP BY lower(sku)
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()

    for (sku_key,) in dup_skus:
        rows = conn.execute(
            sa.text(
                """
                SELECT id
                FROM products
                WHERE lower(sku) = :sku_key
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"sku_key": sku_key},
        ).fetchall()
        keeper_id = rows[0][0]
        for (dup_id,) in rows[1:]:
            conn.execute(
                sa.text("DELETE FROM product_images WHERE product_id = :pid"),
                {"pid": dup_id},
            )
            conn.execute(
                sa.text("DELETE FROM products WHERE id = :pid"),
                {"pid": dup_id},
            )
            _ = keeper_id  # kept for clarity / future inventory remap

    op.drop_index("ix_products_warehouse_id", table_name="products")
    op.drop_index("uq_products_warehouse_sku_lower", table_name="products")
    op.drop_constraint("fk_products_warehouse_id", "products", type_="foreignkey")
    op.drop_column("products", "warehouse_id")

    op.create_index(
        "uq_products_sku_lower",
        "products",
        [sa.text("lower(sku)")],
        unique=True,
    )


def downgrade() -> None:
    conn = op.get_bind()

    op.drop_index("uq_products_sku_lower", table_name="products")

    op.add_column("products", sa.Column("warehouse_id", sa.Uuid(), nullable=True))

    first_wh = conn.execute(
        sa.text(
            "SELECT id FROM warehouses ORDER BY lower(warehouse_code) ASC LIMIT 1"
        )
    ).scalar()
    if first_wh is None:
        conn.execute(
            sa.text(
                """
                INSERT INTO warehouses (id, warehouse_code, name, location, is_active)
                VALUES (
                    '00000000-0000-4000-8000-000000000001'::uuid,
                    'W1',
                    'Default Warehouse',
                    'Unassigned',
                    true
                )
                """
            )
        )
        first_wh = conn.execute(
            sa.text(
                "SELECT id FROM warehouses ORDER BY lower(warehouse_code) ASC LIMIT 1"
            )
        ).scalar()

    conn.execute(
        sa.text("UPDATE products SET warehouse_id = :wid WHERE warehouse_id IS NULL"),
        {"wid": first_wh},
    )

    op.alter_column("products", "warehouse_id", nullable=False)
    op.create_foreign_key(
        "fk_products_warehouse_id",
        "products",
        "warehouses",
        ["warehouse_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_products_warehouse_sku_lower",
        "products",
        ["warehouse_id", sa.text("lower(sku)")],
        unique=True,
    )
    op.create_index(
        "ix_products_warehouse_id",
        "products",
        ["warehouse_id"],
        unique=False,
    )
