from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.warehouse import Warehouse


class Inventory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Live stock of one product in one warehouse (`current_stock` >= 0)."""

    __tablename__ = "inventories"

    product_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    current_stock: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    # Soft holds for unpaid orders. available = current_stock - reserved_qty.
    reserved_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )

    product: Mapped[Product] = relationship()
    warehouse: Mapped[Warehouse] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "warehouse_id",
            name="uq_inventories_product_warehouse",
        ),
        CheckConstraint(
            "current_stock >= 0",
            name="ck_inventories_current_stock_non_negative",
        ),
        CheckConstraint(
            "reserved_qty >= 0",
            name="ck_inventories_reserved_qty_non_negative",
        ),
        CheckConstraint(
            "reserved_qty <= current_stock",
            name="ck_inventories_reserved_lte_stock",
        ),
    )

    @property
    def available_qty(self) -> Decimal:
        return self.current_stock - self.reserved_qty

    def __repr__(self) -> str:
        return (
            f"<Inventory product_id={self.product_id!s} "
            f"warehouse_id={self.warehouse_id!s} stock={self.current_stock}>"
        )
