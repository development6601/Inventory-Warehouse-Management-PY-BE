from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.constants import AlertStatus
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.warehouse import Warehouse


class StockAlert(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """In-app low-stock alert for one product in one warehouse.

    Lifecycle: ACTIVE while stock <= minimum; RESOLVED when stock recovers.
    A later drop below minimum starts a new ACTIVE row (history kept).
    """

    __tablename__ = "stock_alerts"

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
    current_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    minimum_stock_threshold: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    product: Mapped[Product] = relationship()
    warehouse: Mapped[Warehouse] = relationship()

    __table_args__ = (
        CheckConstraint(
            f"status IN ('{AlertStatus.ACTIVE}', '{AlertStatus.RESOLVED}')",
            name="ck_stock_alerts_status",
        ),
        CheckConstraint(
            "current_quantity >= 0",
            name="ck_stock_alerts_current_quantity_non_negative",
        ),
        CheckConstraint(
            "minimum_stock_threshold >= 0",
            name="ck_stock_alerts_minimum_stock_threshold_non_negative",
        ),
        Index(
            "uq_stock_alerts_active_product_warehouse",
            "product_id",
            "warehouse_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_stock_alerts_warehouse_status", "warehouse_id", "status"),
        Index("ix_stock_alerts_status_triggered_at", "status", "triggered_at"),
    )

    def __repr__(self) -> str:
        return (
            f"<StockAlert product_id={self.product_id!s} "
            f"warehouse_id={self.warehouse_id!s} status={self.status!r}>"
        )
