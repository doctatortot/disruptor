"""
Permissions and RBAC

Role-based access control for tenant and station-level permissions.
"""

from enum import Enum
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.db.models.station import StationRole


class Role(str, Enum):
    """Station roles"""

    ADMIN = "admin"
    DJ = "dj"
    PROGRAM_DIRECTOR = "program_director"
    VIEWER = "viewer"


class Permission(str, Enum):
    """Granular permissions"""

    # Media permissions
    MEDIA_VIEW = "media:view"
    MEDIA_UPLOAD = "media:upload"
    MEDIA_EDIT = "media:edit"
    MEDIA_DELETE = "media:delete"

    # Playlist permissions
    PLAYLIST_VIEW = "playlist:view"
    PLAYLIST_CREATE = "playlist:create"
    PLAYLIST_EDIT = "playlist:edit"
    PLAYLIST_DELETE = "playlist:delete"

    # Clockwheel permissions
    CLOCKWHEEL_VIEW = "clockwheel:view"
    CLOCKWHEEL_EDIT = "clockwheel:edit"

    # Station permissions
    STATION_VIEW = "station:view"
    STATION_EDIT = "station:edit"
    STATION_CONTROL = "station:control"  # Skip tracks, etc.

    # Live broadcasting
    LIVE_BROADCAST = "live:broadcast"

    # Analytics
    ANALYTICS_VIEW = "analytics:view"

    # User management
    USERS_MANAGE = "users:manage"


# Default permissions by role
ROLE_PERMISSIONS = {
    Role.ADMIN: [
        # Full access
        Permission.MEDIA_VIEW,
        Permission.MEDIA_UPLOAD,
        Permission.MEDIA_EDIT,
        Permission.MEDIA_DELETE,
        Permission.PLAYLIST_VIEW,
        Permission.PLAYLIST_CREATE,
        Permission.PLAYLIST_EDIT,
        Permission.PLAYLIST_DELETE,
        Permission.CLOCKWHEEL_VIEW,
        Permission.CLOCKWHEEL_EDIT,
        Permission.STATION_VIEW,
        Permission.STATION_EDIT,
        Permission.STATION_CONTROL,
        Permission.LIVE_BROADCAST,
        Permission.ANALYTICS_VIEW,
        Permission.USERS_MANAGE,
    ],
    Role.PROGRAM_DIRECTOR: [
        Permission.MEDIA_VIEW,
        Permission.MEDIA_UPLOAD,
        Permission.MEDIA_EDIT,
        Permission.PLAYLIST_VIEW,
        Permission.PLAYLIST_CREATE,
        Permission.PLAYLIST_EDIT,
        Permission.PLAYLIST_DELETE,
        Permission.CLOCKWHEEL_VIEW,
        Permission.CLOCKWHEEL_EDIT,
        Permission.STATION_VIEW,
        Permission.STATION_CONTROL,
        Permission.ANALYTICS_VIEW,
    ],
    Role.DJ: [
        Permission.MEDIA_VIEW,
        Permission.PLAYLIST_VIEW,
        Permission.STATION_VIEW,
        Permission.LIVE_BROADCAST,
    ],
    Role.VIEWER: [
        Permission.MEDIA_VIEW,
        Permission.PLAYLIST_VIEW,
        Permission.STATION_VIEW,
        Permission.ANALYTICS_VIEW,
    ],
}


class PermissionChecker:
    """
    Check user permissions for tenant and station access.
    """

    def __init__(self, user: User, db: AsyncSession, station_id: Optional[int] = None):
        self.user = user
        self.db = db
        self.station_id = station_id
        self._station_role: Optional[StationRole] = None

    async def _get_station_role(self) -> Optional[StationRole]:
        """Get user's role for the station"""
        if self._station_role is not None:
            return self._station_role

        if not self.station_id:
            return None

        result = await self.db.execute(
            select(StationRole).where(
                StationRole.user_id == self.user.id,
                StationRole.station_id == self.station_id,
            )
        )

        self._station_role = result.scalar_one_or_none()
        return self._station_role

    async def has_permission(self, permission: Permission) -> bool:
        """
        Check if user has a specific permission.

        Args:
            permission: Permission to check

        Returns:
            True if user has permission
        """
        # Superusers have all permissions
        if self.user.is_superuser:
            return True

        # Tenant admins have all permissions within their tenant
        if self.user.is_tenant_admin:
            return True

        # Check station-level permissions
        if self.station_id:
            station_role = await self._get_station_role()

            if not station_role:
                return False

            # Get permissions for role
            role_perms = ROLE_PERMISSIONS.get(Role(station_role.role), [])

            # Check if permission is granted
            if permission in role_perms:
                return True

            # Check for custom permission overrides in station_role.permissions
            custom_perms = station_role.permissions.get("permissions", [])
            if permission.value in custom_perms:
                return True

        return False

    async def can_view_station(self) -> bool:
        """Check if user can view station"""
        return await self.has_permission(Permission.STATION_VIEW)

    async def can_edit_station(self) -> bool:
        """Check if user can edit station settings"""
        return await self.has_permission(Permission.STATION_EDIT)

    async def can_upload_media(self) -> bool:
        """Check if user can upload media"""
        return await self.has_permission(Permission.MEDIA_UPLOAD)

    async def can_edit_playlist(self) -> bool:
        """Check if user can edit playlists"""
        return await self.has_permission(Permission.PLAYLIST_EDIT)

    async def can_edit_clockwheel(self) -> bool:
        """Check if user can edit clockwheels"""
        return await self.has_permission(Permission.CLOCKWHEEL_EDIT)

    async def can_broadcast_live(self) -> bool:
        """Check if user can broadcast live"""
        return await self.has_permission(Permission.LIVE_BROADCAST)
