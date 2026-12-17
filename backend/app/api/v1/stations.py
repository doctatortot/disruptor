"""
Station Management API Endpoints

Endpoints for managing stations within the authenticated tenant.
"""

from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.models.user import User
from app.api.deps import get_current_user, get_current_tenant_admin
from app.schemas.station import StationCreate, StationUpdate, StationResponse
from app.services.station_service import StationService
from app.services.stream_service import (
    StationFilesError,
    StreamError,
    StreamService,
    get_stream_service,
)

router = APIRouter()


@router.post("", response_model=StationResponse, status_code=status.HTTP_201_CREATED)
async def create_station(
    request: StationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Create a new station in the current tenant.

    Requires tenant admin privileges.
    Automatically allocates Liquidsoap and Harbor ports if not provided.
    """
    station_service = StationService(db)

    try:
        station = await station_service.create_station(
            name=request.name,
            short_name=request.short_name,
            description=request.description,
            liquidsoap_port=request.liquidsoap_port,
            harbor_port=request.harbor_port,
            icecast_mount_point=request.icecast_mount_point,
            settings=request.settings,
            branding=request.branding,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except StationFilesError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )

    return station


@router.get("", response_model=List[StationResponse])
async def list_stations(
    skip: int = 0,
    limit: int = 100,
    is_active: bool = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List stations in the current tenant.

    All authenticated users can list stations.
    """
    station_service = StationService(db)

    stations = await station_service.list_stations(
        tenant_id=current_user.tenant_id, skip=skip, limit=limit, is_active=is_active
    )

    return stations


@router.get("/{station_id}", response_model=StationResponse)
async def get_station(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get station by ID within the current tenant.

    All authenticated users can view stations.
    """
    station_service = StationService(db)

    station = await station_service.get_station(station_id)

    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )

    # Ensure station belongs to current tenant
    if station.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    return station


@router.get("/by-short-name/{short_name}", response_model=StationResponse)
async def get_station_by_short_name(
    short_name: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get station by short name within the current tenant.

    All authenticated users can view stations.
    """
    station_service = StationService(db)

    station = await station_service.get_station_by_short_name(
        short_name, tenant_id=current_user.tenant_id
    )

    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station '{short_name}' not found",
        )

    return station


@router.patch("/{station_id}", response_model=StationResponse)
async def update_station(
    station_id: int,
    request: StationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Update station by ID.

    Requires tenant admin privileges.
    """
    station_service = StationService(db)

    # Get station to verify tenant
    station = await station_service.get_station(station_id)

    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )

    # Ensure station belongs to current tenant
    if station.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    try:
        updated_station = await station_service.update_station(
            station_id=station_id,
            name=request.name,
            short_name=request.short_name,
            description=request.description,
            icecast_mount_point=request.icecast_mount_point,
            settings=request.settings,
            branding=request.branding,
            is_active=request.is_active,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return updated_station


@router.delete("/{station_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_station(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
    streams: StreamService = Depends(get_stream_service),
):
    """
    Delete station by ID.

    Requires tenant admin privileges.
    WARNING: This will CASCADE delete all related records (media, playlists, etc.)
    The station's files are moved to stations/.deleted/ in the tenant dataset,
    never destroyed; an operator removes them deliberately.
    """
    station_service = StationService(db)

    # Get station to verify tenant
    station = await station_service.get_station(station_id)

    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )

    # Ensure station belongs to current tenant
    if station.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    # Stop the stream first; refuse to delete if it can't be stopped, or the
    # station's Liquidsoap would keep streaming with no station behind it.
    try:
        streams.teardown(station)
    except StreamError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not stop the station's stream: {e}",
        )

    try:
        deleted = await station_service.delete_station(station_id)
    except StationFilesError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )


@router.get("/{station_id}/stats")
async def get_station_stats(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get station statistics.

    All authenticated users can view station stats.
    """
    station_service = StationService(db)

    # Get station to verify tenant
    station = await station_service.get_station(station_id)

    if not station:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )

    # Ensure station belongs to current tenant
    if station.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    stats = await station_service.get_station_stats(station_id)

    if not stats:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Station {station_id} not found",
        )

    return stats
