"""
Station Service

Station management within tenants with automatic port allocation.
"""

import re
from typing import Optional, List

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.core.tenant_context import get_tenant_context
from app.services.stream_service import retire_station_files

MOUNT_PATTERN = re.compile(r"^/[A-Za-z0-9._/-]+$")


class StationService:
    """Service for station management"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _check_mount(
        self, tenant: Tenant, mount: str, exclude_id: Optional[int] = None
    ) -> None:
        """
        Validate an Icecast mount point.

        All stations share one Icecast server, so a mount must sit under the
        tenant's own '/<slug>/' prefix (no claiming another tenant's stream)
        and be unique server-wide.

        Raises:
            ValueError: If the mount is outside the tenant prefix, malformed,
                or already in use.
        """
        prefix = f"/{tenant.slug}/"
        if not mount.startswith(prefix) or len(mount) == len(prefix):
            raise ValueError(f"Mount point must start with '{prefix}'")
        if not MOUNT_PATTERN.match(mount):
            raise ValueError(
                "Mount point may only contain letters, digits, '.', '_', '-' and '/'"
            )
        result = await self.db.execute(
            select(Station.id).where(Station.icecast_mount_point == mount)
        )
        existing_id = result.scalar_one_or_none()
        if existing_id is not None and existing_id != exclude_id:
            raise ValueError(f"Mount point '{mount}' is already in use")

    async def _allocate_liquidsoap_port(self) -> int:
        """
        Allocate next available Liquidsoap telnet port.

        Returns:
            Next available port number (starting from 1234)
        """
        # Get highest used port
        result = await self.db.execute(select(func.max(Station.liquidsoap_port)))
        max_port = result.scalar_one_or_none()

        if max_port is None:
            # No stations yet, start from 1234
            return 1234

        # Return next port
        return max_port + 1

    async def _allocate_harbor_port(self) -> int:
        """
        Allocate next available Harbor (live DJ) port.

        Returns:
            Next available port number (starting from 8001)
        """
        # Get highest used port
        result = await self.db.execute(select(func.max(Station.harbor_port)))
        max_port = result.scalar_one_or_none()

        if max_port is None:
            # No stations yet, start from 8001
            return 8001

        # Return next port
        return max_port + 1

    async def create_station(
        self,
        name: str,
        short_name: str,
        description: Optional[str] = None,
        liquidsoap_port: Optional[int] = None,
        harbor_port: Optional[int] = None,
        icecast_mount_point: Optional[str] = None,
        settings: Optional[dict] = None,
        branding: Optional[dict] = None,
        tenant_id: Optional[int] = None,
    ) -> Station:
        """
        Create new station.

        Args:
            name: Display name
            short_name: URL-safe identifier
            description: Station description
            liquidsoap_port: Liquidsoap telnet port (auto-allocated if not provided)
            harbor_port: Harbor live DJ port (auto-allocated if not provided)
            icecast_mount_point: Icecast mount point
            settings: Station settings JSON
            branding: Branding configuration JSON
            tenant_id: Tenant ID (uses context if not provided)

        Returns:
            Created station

        Raises:
            ValueError: If station already exists or tenant quota exceeded
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            raise ValueError("tenant_id is required")

        # Check if station short_name exists in tenant
        existing = await self.get_station_by_short_name(short_name, tenant_id)
        if existing:
            raise ValueError(
                f"Station with short_name '{short_name}' already exists in this tenant"
            )

        # Check tenant station quota
        tenant_result = await self.db.execute(
            select(Tenant).where(Tenant.id == tenant_id)
        )
        tenant = tenant_result.scalar_one_or_none()

        if not tenant:
            raise ValueError(f"Tenant {tenant_id} not found")

        # Count existing stations
        station_count_result = await self.db.execute(
            select(func.count(Station.id)).where(Station.tenant_id == tenant_id)
        )
        station_count = station_count_result.scalar_one()

        if station_count >= tenant.max_stations:
            raise ValueError(
                f"Tenant has reached maximum station limit ({tenant.max_stations})"
            )

        # Allocate ports if not provided
        if liquidsoap_port is None:
            liquidsoap_port = await self._allocate_liquidsoap_port()

        if harbor_port is None:
            harbor_port = await self._allocate_harbor_port()

        # Mounts live on one shared Icecast, so namespace them by tenant.
        if icecast_mount_point is None:
            icecast_mount_point = f"/{tenant.slug}/{short_name}"
        await self._check_mount(tenant, icecast_mount_point)

        # A folder left by an earlier station with this short name (deleted
        # before deletion moved files aside) would go straight on air: move
        # it aside so the new station starts with an empty library.
        retire_station_files(tenant, short_name, "orphan")

        # Create station
        station = Station(
            tenant_id=tenant_id,
            name=name,
            short_name=short_name,
            description=description,
            liquidsoap_port=liquidsoap_port,
            harbor_port=harbor_port,
            icecast_mount_point=icecast_mount_point,
            settings=settings or {},
            branding=branding or {},
            is_active=True,
        )

        self.db.add(station)
        await self.db.commit()
        await self.db.refresh(station)

        return station

    async def get_station(self, station_id: int) -> Optional[Station]:
        """
        Get station by ID.

        Args:
            station_id: Station ID

        Returns:
            Station or None if not found
        """
        result = await self.db.execute(select(Station).where(Station.id == station_id))
        return result.scalar_one_or_none()

    async def get_station_by_short_name(
        self, short_name: str, tenant_id: Optional[int] = None
    ) -> Optional[Station]:
        """
        Get station by short_name within tenant.

        Args:
            short_name: Station short name
            tenant_id: Tenant ID (uses context if not provided)

        Returns:
            Station or None if not found
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            raise ValueError("tenant_id is required")

        result = await self.db.execute(
            select(Station).where(
                Station.short_name == short_name, Station.tenant_id == tenant_id
            )
        )
        return result.scalar_one_or_none()

    async def list_stations(
        self,
        tenant_id: Optional[int] = None,
        skip: int = 0,
        limit: int = 100,
        is_active: Optional[bool] = None,
    ) -> List[Station]:
        """
        List stations within tenant.

        Args:
            tenant_id: Tenant ID (uses context if not provided)
            skip: Number of records to skip
            limit: Maximum number of records to return
            is_active: Filter by active status

        Returns:
            List of stations
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            raise ValueError("tenant_id is required")

        query = select(Station).where(Station.tenant_id == tenant_id)

        if is_active is not None:
            query = query.where(Station.is_active == is_active)

        query = query.offset(skip).limit(limit).order_by(Station.created_at.desc())

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def update_station(
        self,
        station_id: int,
        name: Optional[str] = None,
        short_name: Optional[str] = None,
        description: Optional[str] = None,
        icecast_mount_point: Optional[str] = None,
        settings: Optional[dict] = None,
        branding: Optional[dict] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Station]:
        """
        Update station.

        Args:
            station_id: Station ID
            name: New display name
            short_name: New short name
            description: New description
            icecast_mount_point: New mount point
            settings: New settings
            branding: New branding
            is_active: New active status

        Returns:
            Updated station or None if not found
        """
        station = await self.get_station(station_id)

        if not station:
            return None

        # Update fields
        if name is not None:
            station.name = name

        if short_name is not None and short_name != station.short_name:
            # The station's music folder is named after its short name, so
            # renaming it would silently orphan the whole library.
            raise ValueError(
                "A station's short name can't be changed after it is created"
            )

        if description is not None:
            station.description = description

        if icecast_mount_point is not None:
            tenant = await self.db.get(Tenant, station.tenant_id)
            await self._check_mount(tenant, icecast_mount_point, exclude_id=station.id)
            station.icecast_mount_point = icecast_mount_point

        if settings is not None:
            station.settings = settings

        if branding is not None:
            station.branding = branding

        if is_active is not None:
            station.is_active = is_active

        await self.db.commit()
        await self.db.refresh(station)

        return station

    async def delete_station(self, station_id: int) -> bool:
        """
        Delete station.

        Args:
            station_id: Station ID

        Returns:
            True if deleted, False if not found

        Note:
            This will CASCADE delete all related records (media, playlists, etc.)
            The station's folder is moved to stations/.deleted/, never removed.
        """
        station = await self.get_station(station_id)

        if not station:
            return False

        # Move the files aside first: if that fails nothing has changed and
        # the caller can retry (raises StationFilesError).
        tenant = await self.db.get(Tenant, station.tenant_id)
        retire_station_files(tenant, station.short_name, str(station.id))

        await self.db.delete(station)
        await self.db.commit()

        return True

    async def get_station_stats(self, station_id: int) -> Optional[dict]:
        """
        Get station statistics.

        Args:
            station_id: Station ID

        Returns:
            Statistics dictionary or None if station not found
        """
        station = await self.get_station(station_id)

        if not station:
            return None

        # TODO: Implement actual statistics gathering
        # This is a placeholder for future implementation
        return {
            "station_id": station_id,
            "total_media": 0,
            "total_playlists": 0,
            "total_play_time_hours": 0,
            "listener_count": 0,
            "is_streaming": False,
            "is_live": False,
        }
