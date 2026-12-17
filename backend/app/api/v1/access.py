"""Shared station access check for station sub-resources (stream, tracks)."""

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.services.station_service import StationService


async def load_station(
    db: AsyncSession, station_id: int, user: User
) -> tuple[Tenant, Station]:
    """404 if the station doesn't exist, 403 if it's another tenant's."""
    station = await StationService(db).get_station(station_id)
    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )
    if station.tenant_id != user.tenant_id and not user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )
    tenant = await db.get(Tenant, station.tenant_id)
    return tenant, station
