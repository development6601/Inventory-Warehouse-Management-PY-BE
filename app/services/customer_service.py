from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from app.core.security import hash_password
from app.models import Customer, RefreshToken, Role, User
from app.models.constants import RoleCode
from app.schemas.customers import (
    CustomerCreateRequest,
    CustomerListResponse,
    CustomerResponse,
    CustomerStatusResponse,
    CustomerUpdateRequest,
)


def _get_customer_role(db: Session) -> Role:
    role = db.scalar(select(Role).where(Role.code == RoleCode.CUSTOMER))
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="CUSTOMER role is not configured. Run the seed script.",
        )
    return role


def _load_customer(db: Session, customer_id: UUID) -> Customer | None:
    return db.scalar(
        select(Customer)
        .where(Customer.id == customer_id)
        .options(joinedload(Customer.user))
    )


def _load_customer_by_user_id(db: Session, user_id: UUID) -> Customer | None:
    return db.scalar(
        select(Customer)
        .where(Customer.user_id == user_id)
        .options(joinedload(Customer.user))
    )


def serialize_customer(
    customer: Customer,
    *,
    include_stripe_ids: bool = True,
) -> CustomerResponse:
    user = customer.user
    return CustomerResponse(
        id=customer.id,
        user_id=customer.user_id,
        name=customer.name,
        email=user.email,
        phone=customer.phone,
        address=customer.address,
        is_active=customer.is_active and user.is_active,
        stripe_customer_id=(
            customer.stripe_customer_id if include_stripe_ids else None
        ),
        created_at=customer.created_at,
        updated_at=customer.updated_at,
    )


def get_customer_for_user(db: Session, user_id: UUID) -> Customer:
    customer = _load_customer_by_user_id(db, user_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer profile not found for this account.",
        )
    if not customer.is_active or not customer.user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This customer account is inactive.",
        )
    return customer


def create_customer(db: Session, payload: CustomerCreateRequest) -> CustomerResponse:
    existing = db.scalar(
        select(User).where(func.lower(User.email) == str(payload.email).lower())
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    role = _get_customer_role(db)
    user = User(
        role_id=role.id,
        name=payload.name.strip(),
        email=str(payload.email).lower(),
        phone=payload.phone.strip(),
        address=payload.address,
        password_hash=hash_password(payload.password),
        joining_date=date.today(),
        is_active=True,
    )
    db.add(user)
    db.flush()

    customer = Customer(
        user_id=user.id,
        name=payload.name.strip(),
        phone=payload.phone.strip(),
        address=payload.address,
        is_active=True,
    )
    db.add(customer)
    db.commit()

    loaded = _load_customer(db, customer.id)
    assert loaded is not None
    return serialize_customer(loaded)


def list_customers(
    db: Session,
    *,
    q: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> CustomerListResponse:
    filters = []
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Customer.name.ilike(pattern),
                Customer.phone.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    if is_active is not None:
        filters.append(Customer.is_active.is_(is_active))
        filters.append(User.is_active.is_(is_active))

    base = select(Customer).join(User, User.id == Customer.user_id)
    if filters:
        base = base.where(*filters)

    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.options(joinedload(Customer.user))
        .order_by(Customer.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique().all()

    return CustomerListResponse(
        items=[serialize_customer(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_customer(db: Session, customer_id: UUID) -> CustomerResponse:
    customer = _load_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
    return serialize_customer(customer)


def update_customer(
    db: Session,
    customer_id: UUID,
    payload: CustomerUpdateRequest,
) -> CustomerResponse:
    customer = _load_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
    user = customer.user
    if payload.name is not None:
        customer.name = payload.name
        user.name = payload.name
    if payload.phone is not None:
        customer.phone = payload.phone
        user.phone = payload.phone
    if payload.address is not None:
        customer.address = payload.address
        user.address = payload.address
    db.add(customer)
    db.add(user)
    db.commit()
    loaded = _load_customer(db, customer_id)
    assert loaded is not None
    return serialize_customer(loaded)


def update_me(
    db: Session,
    user_id: UUID,
    payload: CustomerUpdateRequest,
) -> CustomerResponse:
    customer = get_customer_for_user(db, user_id)
    updated = update_customer(db, customer.id, payload)
    # Customer self-profile never exposes Stripe internal IDs.
    return updated.model_copy(update={"stripe_customer_id": None})


def set_customer_status(
    db: Session,
    customer_id: UUID,
    *,
    is_active: bool,
) -> CustomerStatusResponse:
    customer = _load_customer(db, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
    user = customer.user
    customer.is_active = is_active
    user.is_active = is_active
    if not is_active:
        user.token_version = int(user.token_version or 0) + 1
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user.id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(timezone.utc))
        )
    db.add(customer)
    db.add(user)
    db.commit()
    return CustomerStatusResponse(
        id=customer.id,
        email=user.email,
        is_active=is_active,
    )
