"""
Station Model

Multi-station support within tenants.
"""

import secrets
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.tenant import Tenant
    from app.db.models.user import User


class Station(Base, TimestampMixin):
    """
    Station model - Multiple stations per tenant.

    Each station:
    - Belongs to a tenant
    - Has dedicated Liquidsoap process
    - Has unique ports (telnet, harbor)
    - Has Icecast mount point
    """

    __tablename__ = "stations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "short_name", name="uq_tenant_station_short_name"
        ),
        # One shared Icecast server: mounts must be unique across all tenants.
        UniqueConstraint("icecast_mount_point", name="uq_station_icecast_mount"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # Tenant relationship
    tenant_id: Mapped[int] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Basic info
    name: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="Display name"
    )
    short_name: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Short identifier (URL-safe, unique within tenant)",
    )
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Streaming configuration
    liquidsoap_port: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        nullable=False,
        comment="Telnet port for Liquidsoap control",
    )
    harbor_port: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        nullable=False,
        comment="Harbor port for live DJ connections",
    )
    # Desired stream state: set by stream start/restart, cleared by stop.
    # disruptor-streams.service restores it at boot (systemd units are only
    # started, not enabled, so without this every station is off after a reboot).
    stream_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
        comment="Stream should be running (restored at boot)",
    )

    # Secret for live DJ (harbor) source connections. Never part of
    # StationResponse; exposed only to tenant admins via GET .../stream.
    harbor_password: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=lambda: secrets.token_urlsafe(24),
        comment="Live DJ (harbor) source password",
    )
    icecast_mount_point: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="Icecast mount point (e.g., /station)"
    )

    # Settings
    settings: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Station-specific settings (bitrate, format, etc.)",
    )
    branding: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Station branding (logo, colors, CSS)",
    )

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="stations")

    station_roles: Mapped[list["StationRole"]] = relationship(
        "StationRole", back_populates="station", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"<Station(id={self.id}, name='{self.name}', tenant_id={self.tenant_id})>"
        )


class StationRole(Base, TimestampMixin):
    """
    Station Role - RBAC per station.

    Defines user permissions for specific stations.
    """

    __tablename__ = "station_roles"
    __table_args__ = (
        UniqueConstraint("user_id", "station_id", name="uq_user_station"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    station_id: Mapped[int] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), nullable=False
    )

    role: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="Role: admin, dj, program_director, viewer"
    )

    permissions: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="Station-specific permission overrides",
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="station_roles")

    station: Mapped["Station"] = relationship("Station", back_populates="station_roles")

    def __repr__(self) -> str:
        return f"<StationRole(user_id={self.user_id}, station_id={self.station_id}, role='{self.role}')>"
