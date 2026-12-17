"""
Tenant Model

Root of multi-tenant hierarchy. Each tenant represents one organization
with complete data isolation.
"""

from typing import TYPE_CHECKING
from sqlalchemy import Boolean, Integer, String, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.user import User
    from app.db.models.station import Station


class Tenant(Base, TimestampMixin):
    """
    Tenant model - Organization-level isolation.

    Each tenant gets:
    - Dedicated ZFS dataset (disruptor-media/tenants/{slug})
    - Storage quota enforcement
    - Complete data isolation
    - Multiple users and stations
    """

    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
        index=True,
        comment="URL-safe identifier (e.g., 'radio-network-inc')",
    )
    name: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="Display name"
    )

    # Settings
    settings: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Tenant-specific settings",
    )
    branding: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Custom branding (CSS, logo URLs, colors)",
    )

    # Quotas
    storage_quota_gb: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=100,
        comment="Storage quota in GB (enforced at ZFS level)",
    )
    max_stations: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, comment="Maximum number of stations allowed"
    )

    # Billing
    subscription_tier: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Subscription tier (free, starter, pro, enterprise)",
    )

    # Status
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, comment="Whether tenant is active"
    )

    # Relationships
    users: Mapped[list["User"]] = relationship(
        "User", back_populates="tenant", cascade="all, delete-orphan"
    )

    stations: Mapped[list["Station"]] = relationship(
        "Station", back_populates="tenant", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Tenant(id={self.id}, slug='{self.slug}', name='{self.name}')>"

    @property
    def zfs_dataset_path(self) -> str:
        """Get ZFS dataset path for this tenant"""
        return f"disruptor-media/tenants/{self.slug}"
