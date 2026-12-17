"""
Tenant Service

CRUD operations with automatic ZFS dataset management.
"""

import logging
from typing import Optional
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.tenant import Tenant
from app.utils.zfs import ZFSManager, ZFSError
from app.config import settings

logger = logging.getLogger(__name__)

# Tenant dataset lifecycle, stored on the dataset as a ZFS user property:
#   pending -> active (create mounted + committed) -> deleted (tenant removed,
#   media kept for an operator). Only `pending` datasets may be resumed.
STATE_PROP = "com.disruptor:state"
STATE_PENDING = "pending"
STATE_ACTIVE = "active"
STATE_DELETED = "deleted"


class TenantService:
    """Service for tenant management with ZFS integration"""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.zfs = ZFSManager(media_pool=settings.zfs_media_pool)

    async def create_tenant(
        self,
        slug: str,
        name: str,
        storage_quota_gb: int = None,
        max_stations: int = 5,
        subscription_tier: Optional[str] = None,
    ) -> Tenant:
        """
        Create new tenant with ZFS dataset.

        Args:
            slug: URL-safe identifier
            name: Display name
            storage_quota_gb: Storage quota in GB
            max_stations: Maximum number of stations
            subscription_tier: Subscription tier

        Returns:
            Created tenant

        Raises:
            ValueError: If tenant already exists
            ZFSError: If ZFS dataset creation fails
        """
        # Check if tenant exists
        existing = await self.get_tenant_by_slug(slug)
        if existing:
            raise ValueError(f"Tenant with slug '{slug}' already exists")

        # Use default quota if not specified
        if storage_quota_gb is None:
            storage_quota_gb = settings.zfs_default_quota_gb

        # Create database record
        tenant = Tenant(
            slug=slug,
            name=name,
            storage_quota_gb=storage_quota_gb,
            max_stations=max_stations,
            subscription_tier=subscription_tier,
            is_active=True,
        )

        self.db.add(tenant)
        await self.db.flush()  # Get tenant ID

        # Create (or resume) the tenant's ZFS dataset
        dataset_name = f"tenants/{slug}"
        try:
            if self.zfs.dataset_exists(dataset_name):
                # Only resume a dataset left by an earlier *failed* create
                # (state=pending: nothing can have been written to it). Anything
                # else may be a deleted tenant's media: never hand that to a
                # new tenant that happens to reuse the slug.
                state = self.zfs.get_user_property(dataset_name, STATE_PROP)
                if state != STATE_PENDING:
                    raise ValueError(
                        f"A ZFS dataset for '{slug}' already exists "
                        f"(state={state or 'unknown'}), possibly a deleted "
                        "tenant's media. Remove it or choose another slug."
                    )
                self.zfs.set_quota(dataset_name, storage_quota_gb)
                self.zfs.set_user_property(
                    dataset_name, "com.disruptor:tenant_id", str(tenant.id)
                )
                self.zfs.ensure_mounted(dataset_name)
            else:
                self.zfs.create_dataset(
                    dataset_name=dataset_name,
                    quota=storage_quota_gb,
                    compression="lz4" if settings.zfs_enable_compression else "off",
                    recordsize="1M",  # Optimized for large media files
                    atime=False,  # Don't update access times
                    properties={
                        "com.disruptor:tenant_id": str(tenant.id),
                        "com.disruptor:created": datetime.now(timezone.utc).strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                        STATE_PROP: STATE_PENDING,
                    },
                )
            self.zfs.set_user_property(dataset_name, STATE_PROP, STATE_ACTIVE)
        except ZFSError as e:
            # A dataset left behind here stays state=pending, so a retry resumes it.
            await self.db.rollback()
            raise ValueError(f"Failed to create ZFS dataset: {e}") from e
        except ValueError:
            await self.db.rollback()
            raise

        await self.db.commit()
        await self.db.refresh(tenant)

        return tenant

    async def get_tenant(self, tenant_id: int) -> Optional[Tenant]:
        """
        Get tenant by ID.

        Args:
            tenant_id: Tenant ID

        Returns:
            Tenant or None if not found
        """
        result = await self.db.execute(select(Tenant).where(Tenant.id == tenant_id))
        return result.scalar_one_or_none()

    async def get_tenant_by_slug(self, slug: str) -> Optional[Tenant]:
        """
        Get tenant by slug.

        Args:
            slug: Tenant slug

        Returns:
            Tenant or None if not found
        """
        result = await self.db.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def list_tenants(
        self, skip: int = 0, limit: int = 100, is_active: Optional[bool] = None
    ) -> list[Tenant]:
        """
        List all tenants.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records to return
            is_active: Filter by active status

        Returns:
            List of tenants
        """
        query = select(Tenant)

        if is_active is not None:
            query = query.where(Tenant.is_active == is_active)

        query = query.offset(skip).limit(limit).order_by(Tenant.created_at.desc())

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def update_tenant(
        self,
        tenant_id: int,
        name: Optional[str] = None,
        storage_quota_gb: Optional[int] = None,
        max_stations: Optional[int] = None,
        subscription_tier: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Tenant]:
        """
        Update tenant.

        Args:
            tenant_id: Tenant ID
            name: New display name
            storage_quota_gb: New storage quota
            max_stations: New max stations
            subscription_tier: New subscription tier
            is_active: New active status

        Returns:
            Updated tenant or None if not found
        """
        tenant = await self.get_tenant(tenant_id)

        if not tenant:
            return None

        # Update fields
        if name is not None:
            tenant.name = name

        if storage_quota_gb is not None:
            # Update ZFS quota
            try:
                self.zfs.set_quota(f"tenants/{tenant.slug}", storage_quota_gb)
                tenant.storage_quota_gb = storage_quota_gb
            except ZFSError as e:
                raise ValueError(f"Failed to update ZFS quota: {e}") from e

        if max_stations is not None:
            tenant.max_stations = max_stations

        if subscription_tier is not None:
            tenant.subscription_tier = subscription_tier

        if is_active is not None:
            tenant.is_active = is_active

        await self.db.commit()
        await self.db.refresh(tenant)

        return tenant

    async def delete_tenant(self, tenant_id: int, force: bool = False) -> bool:
        """
        Delete tenant and ZFS dataset.

        Args:
            tenant_id: Tenant ID
            force: Force deletion even if tenant has data

        Returns:
            True if deleted

        Raises:
            ValueError: If tenant has data and force=False
        """
        tenant = await self.get_tenant(tenant_id)

        if not tenant:
            return False

        # Check if tenant has stations. (Explicit count: touching the lazy
        # tenant.stations relationship in async code raised MissingGreenlet,
        # so every tenant delete returned 500.)
        from app.db.models.station import Station

        station_count = await self.db.scalar(
            select(func.count())
            .select_from(Station)
            .where(Station.tenant_id == tenant.id)
        )
        if not force and station_count:
            raise ValueError(
                f"Tenant has {station_count} stations. Use force=True to delete anyway."
            )

        # Never destroy media from the API. The dataset is marked deleted and
        # left for an operator to remove deliberately (the service user isn't
        # delegated `destroy`; find them with: zfs get -r com.disruptor:state).
        try:
            self.zfs.set_user_property(
                f"tenants/{tenant.slug}", STATE_PROP, STATE_DELETED
            )
        except ZFSError as e:
            logger.warning(
                "Could not mark dataset of tenant %s deleted: %s", tenant.slug, e
            )

        # Delete from database (CASCADE will delete related records)
        await self.db.delete(tenant)
        await self.db.commit()

        return True

    async def get_storage_stats(self, tenant_id: int) -> Optional[dict]:
        """
        Get ZFS storage statistics for tenant.

        Args:
            tenant_id: Tenant ID

        Returns:
            Storage statistics or None if tenant not found
        """
        tenant = await self.get_tenant(tenant_id)

        if not tenant:
            return None

        try:
            properties = self.zfs.get_properties(f"tenants/{tenant.slug}")

            # Parse ZFS properties
            used_bytes = int(properties.get("used", 0))
            available_bytes = int(properties.get("available", 0))
            quota_bytes = int(properties.get("quota", 0))
            compress_ratio = properties.get("compressratio", "1.00x")

            # Calculate percentage
            percentage_used = 0
            if quota_bytes > 0:
                percentage_used = (used_bytes / quota_bytes) * 100

            return {
                "tenant_id": tenant_id,
                "slug": tenant.slug,
                "used_bytes": used_bytes,
                "used_gb": round(used_bytes / (1024**3), 2),
                "available_bytes": available_bytes,
                "available_gb": round(available_bytes / (1024**3), 2),
                "quota_bytes": quota_bytes,
                "quota_gb": tenant.storage_quota_gb,
                "percentage_used": round(percentage_used, 2),
                "compression_ratio": compress_ratio,
            }

        except ZFSError as e:
            raise ValueError(f"Failed to get storage stats: {e}") from e

    async def create_snapshot(
        self, tenant_id: int, snapshot_name: Optional[str] = None
    ) -> str:
        """
        Create ZFS snapshot for tenant.

        Args:
            tenant_id: Tenant ID
            snapshot_name: Snapshot name (defaults to timestamp)

        Returns:
            Full snapshot path

        Raises:
            ValueError: If tenant not found
            ZFSError: If snapshot creation fails
        """
        tenant = await self.get_tenant(tenant_id)

        if not tenant:
            raise ValueError(f"Tenant {tenant_id} not found")

        # Generate snapshot name if not provided
        if snapshot_name is None:
            snapshot_name = datetime.now().strftime("%Y-%m-%d-%H%M%S")

        snapshot_path = self.zfs.create_snapshot(
            dataset_name=f"tenants/{tenant.slug}",
            snapshot_name=snapshot_name,
            recursive=True,  # Snapshot all stations
        )

        return snapshot_path
