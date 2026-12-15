"""Monthly company-wide sales snapshot rows (F2 job 4)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.product import Product


class MonthlySales(UUIDPrimaryKeyMixin, Base):
    """One product line per calendar month (all warehouses summed)."""

    __tablename__ = "monthly_sales"

    period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    product_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    sku: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity_sold: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )

    product: Mapped[Product | None] = relationship(foreign_keys=[product_id])

    __table_args__ = (
        UniqueConstraint("period", "sku", name="uq_monthly_sales_period_sku"),
    )

    def __repr__(self) -> str:
        return f"<MonthlySales period={self.period!r} sku={self.sku!r}>"
