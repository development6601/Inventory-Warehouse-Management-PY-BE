from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.user import User
    from app.models.warehouse import Warehouse


class StockTransfer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Transfer header: who moved stock, optional why, unique auto reference."""

    __tablename__ = "stock_transfers"

    reference_number: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        unique=True,
    )
    source_warehouse_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    destination_warehouse_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    transferred_by_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_warehouse: Mapped[Warehouse] = relationship(
        foreign_keys=[source_warehouse_id],
    )
    destination_warehouse: Mapped[Warehouse] = relationship(
        foreign_keys=[destination_warehouse_id],
    )
    transferred_by: Mapped[User] = relationship(foreign_keys=[transferred_by_id])
    items: Mapped[list[StockTransferItem]] = relationship(
        back_populates="transfer",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "source_warehouse_id <> destination_warehouse_id",
            name="ck_stock_transfers_distinct_warehouses",
        ),
    )

    def __repr__(self) -> str:
        return f"<StockTransfer ref={self.reference_number!r}>"


class StockTransferItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "stock_transfer_items"

    transfer_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("stock_transfers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    transfer: Mapped[StockTransfer] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "transfer_id",
            "product_id",
            name="uq_stock_transfer_items_transfer_product",
        ),
        CheckConstraint(
            "quantity > 0",
            name="ck_stock_transfer_items_quantity_positive",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<StockTransferItem transfer_id={self.transfer_id!s} "
            f"product_id={self.product_id!s} qty={self.quantity}>"
        )
