"""
Station Media Library API Endpoints

Mounted under /stations, e.g. POST /api/v1/stations/{id}/tracks.
Uploaded tracks go straight into the station's music directory, which the
station's Liquidsoap watches: upload = on rotation, delete = off rotation.
"""

from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_admin, get_current_user
from app.api.v1.access import load_station
from app.db.models.user import User
from app.db.session import get_db
from app.schemas.track import TrackList, TrackResponse
from app.services.media_service import DuplicateTrack, MediaError, MediaService

router = APIRouter()


@router.post(
    "/{station_id}/tracks",
    response_model=TrackResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_track(
    station_id: int,
    file: UploadFile = File(
        ..., description="Audio file (mp3, flac, ogg, m4a, wav, aac)"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Add a track to the station's library. The file is identified by parsing
    it, not by its name; duplicates (same audio bytes) are rejected with 409.
    Requires tenant admin.
    """
    tenant, station = await load_station(db, station_id, current_user)
    try:
        return await MediaService(db).add_track(
            tenant, station, file.file, file.filename
        )
    except DuplicateTrack as e:
        raise HTTPException(
            status_code=e.status,
            detail={"message": str(e), "track_id": e.track_id},
        )
    except MediaError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    finally:
        await file.close()


@router.get("/{station_id}/tracks", response_model=TrackList)
async def list_tracks(
    station_id: int,
    q: Optional[str] = Query(
        None, max_length=200, description="Search title/artist/album/filename"
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List the station's library. Any user in the tenant."""
    _, station = await load_station(db, station_id, current_user)
    items, total = await MediaService(db).list_tracks(station.id, q, limit, offset)
    return TrackList(items=items, total=total, limit=limit, offset=offset)


@router.get("/{station_id}/tracks/{track_id}", response_model=TrackResponse)
async def get_track(
    station_id: int,
    track_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _, station = await load_station(db, station_id, current_user)
    track = await MediaService(db).get_track(station.id, track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Track not found"
        )
    return track


@router.delete(
    "/{station_id}/tracks/{track_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_track(
    station_id: int,
    track_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """Remove a track from the library and from rotation. Requires tenant admin."""
    tenant, station = await load_station(db, station_id, current_user)
    service = MediaService(db)
    track = await service.get_track(station.id, track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Track not found"
        )
    await service.delete_track(tenant, station, track)
