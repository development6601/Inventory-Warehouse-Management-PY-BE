from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Shopper profile linked 1:1 to a users row with role CUSTOMER.

    Login/password live on `users`. This table holds shopping profile fields
    and optional Stripe customer id. Customers have no user_warehouses row —
    they pick a warehouse on the cart instead.
    """

    __tablename__ = "customers"

    # Auth account (CUSTOMER role). One profile per login user.
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        unique=True,
    )
    # Which warehouse cart GET /cart and checkout use (other WH carts stay saved).
    active_warehouse_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )

    user: Mapped[User] = relationship(foreign_keys=[user_id])

    def __repr__(self) -> str:
        return f"<Customer id={self.id!s} user_id={self.user_id!s}>"
