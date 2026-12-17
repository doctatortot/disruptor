"""
Station Stream API Endpoints

Start/stop a station's Liquidsoap stream and report its state.
Mounted under /stations, e.g. GET /api/v1/stations/{id}/stream.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_admin, get_current_user
from app.api.v1.access import load_station
from app.config import settings
from app.db.models.station import Station
from app.db.models.user import User
from app.db.session import get_db
from app.schemas.stream import HarborConnection, NowPlaying, StreamStatus
from app.services.stream_service import (
    HARBOR_MOUNT,
    HARBOR_USER,
    StreamError,
    StreamService,
    get_stream_service,
    listen_url,
)

router = APIRouter()


def _status(
    station: Station, state: str, user: User, streams: StreamService
) -> StreamStatus:
    # Best effort: a station that can't be asked shows now_playing = null.
    now = streams.now_playing(station) if state == "active" else None
    harbor = None
    if user.is_tenant_admin or user.is_superuser:
        harbor = HarborConnection(
            host=settings.harbor_public_host,
            port=station.harbor_port,
            mount=HARBOR_MOUNT,
            user=HARBOR_USER,
            password=station.harbor_password,
        )
    return StreamStatus(
        station_id=station.id,
        state=state,
        mount=station.icecast_mount_point,
        listen_url=listen_url(station),
        now_playing=NowPlaying(**now) if now else None,
        harbor=harbor,
    )


@router.get("/{station_id}/stream", response_model=StreamStatus)
async def get_stream(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    streams: StreamService = Depends(get_stream_service),
):
    """
    Stream state and listen URL. Tenant admins also get the live DJ
    (harbor) connection details.
    """
    _, station = await load_station(db, station_id, current_user)
    try:
        state = streams.state(station)
    except StreamError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )
    return _status(station, state, current_user, streams)


# Declared before /stream/{action} so "skip" isn't matched as an action.
@router.post("/{station_id}/stream/skip", response_model=StreamStatus)
async def skip_track(
    station_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
    streams: StreamService = Depends(get_stream_service),
):
    """
    Skip the current automation track. 409 when there is nothing to skip:
    the stream isn't running, a live DJ is on air, or it's playing silence.
    Requires tenant admin.
    """
    _, station = await load_station(db, station_id, current_user)
    try:
        if streams.state(station) != "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Stream is not running"
            )
        result = streams.skip(station)
    except StreamError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )
    if result == "live":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A live DJ is on air; live shows can't be skipped",
        )
    if result == "nothing":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nothing to skip (the station is playing silence)",
        )
    return _status(station, "active", current_user, streams)


@router.post("/{station_id}/stream/{action}", response_model=StreamStatus)
async def control_stream(
    station_id: int,
    action: Literal["start", "stop", "restart"],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
    streams: StreamService = Depends(get_stream_service),
):
    """
    Start, stop or restart the station's stream. start/restart rewrite the
    Liquidsoap config from the current station settings first.
    Requires tenant admin.
    """
    tenant, station = await load_station(db, station_id, current_user)
    if action != "stop" and not station.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Station is inactive; activate it before starting the stream",
        )
    try:
        state = streams.control(tenant, station, action)
    except StreamError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )
    # Remember the intent so disruptor-streams.service restores it at boot.
    station.stream_enabled = action != "stop"
    await db.commit()
    return _status(station, state, current_user, streams)
