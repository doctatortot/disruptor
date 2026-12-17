"""
User Model

Tenant-scoped user accounts with RBAC.
"""

from typing import TYPE_CHECKING
from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.tenant import Tenant
    from app.db.models.station import StationRole


class User(Base, TimestampMixin):
    """
    User model - Belongs to a tenant.

    Each user:
    - Belongs to exactly one tenant
    - Can have different roles per station
    - Can be a tenant admin (manage tenant settings)
    - System superusers can access any tenant
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # Tenant relationship (CASCADE DELETE)
    tenant_id: Mapped[int] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Authentication
    email: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="Email address (unique within tenant)"
    )
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Permissions
    is_tenant_admin: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Can manage tenant settings and users",
    )
    is_superuser: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="System superuser (can access any tenant)",
    )

    # Global permissions (JSON)
    global_permissions: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Global permissions across all stations",
    )

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="users")

    station_roles: Mapped[list["StationRole"]] = relationship(
        "StationRole", back_populates="user", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<User(id={self.id}, email='{self.email}', tenant_id={self.tenant_id})>"

    # Must live in the class body: assigning __table_args__ after the class
    # is built is silently ignored by SQLAlchemy declarative.
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_tenant_email"),)
