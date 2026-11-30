from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.stock_transfer import StockTransfer
    from app.models.user import User
    from app.models.warehouse import Warehouse


class InventoryTransaction(UUIDPrimaryKeyMixin, Base):
    """Immutable stock history (IN / OUT / ADJUSTMENT / TRANSFER). No updates."""

    __tablename__ = "inventory_transactions"

    product_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    transaction_type: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity_before: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    quantity_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    quantity_delta: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    transfer_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("stock_transfers.id", ondelete="RESTRICT"),
        nullable=True,
    )
    transfer_direction: Mapped[str | None] = mapped_column(String(20), nullable=True)
    performed_by_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    product: Mapped[Product] = relationship()
    warehouse: Mapped[Warehouse] = relationship()
    transfer: Mapped[StockTransfer | None] = relationship()
    performed_by: Mapped[User] = relationship(foreign_keys=[performed_by_id])

    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('IN', 'OUT', 'ADJUSTMENT', 'TRANSFER')",
            name="ck_inventory_transactions_type",
        ),
        CheckConstraint(
            "transfer_direction IS NULL OR transfer_direction IN ('OUT', 'IN')",
            name="ck_inventory_transactions_transfer_direction",
        ),
        Index("ix_inventory_transactions_warehouse_created", "warehouse_id", "created_at"),
        Index("ix_inventory_transactions_product_created", "product_id", "created_at"),
        Index("ix_inventory_transactions_reference_number", "reference_number"),
        Index("ix_inventory_transactions_transfer_id", "transfer_id"),
        Index(
            "ix_inventory_transactions_type_created",
            "transaction_type",
            "created_at",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<InventoryTransaction type={self.transaction_type!r} "
            f"ref={self.reference_number!r}>"
        )
