"""
Media Service

Station media library: upload, list, delete. Files live in the station's
music directory, which Liquidsoap watches, so a track is on rotation as soon
as it lands there and off it as soon as it is deleted.

Safety rules:
- The upload is streamed to a staging dir on the same filesystem, hashed and
  size-checked as it goes, then renamed into place atomically. Liquidsoap
  never sees a partial file.
- What a file *is* comes from parsing it (mutagen), never from its name or
  Content-Type.
- The stored filename comes from the content hash. User-supplied names are
  only kept as metadata, so they can't traverse paths.
"""

import errno
import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Optional

import mutagen
from mutagen.aac import AAC
from mutagen.flac import FLAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.db.models.track import Track
from app.services.stream_service import station_music_dir

CHUNK = 1024 * 1024

# Parsed type -> canonical extension. Order matters: mutagen.File picks by score.
FORMATS = {
    MP3: "mp3",
    FLAC: "flac",
    OggVorbis: "ogg",
    MP4: "m4a",
    WAVE: "wav",
    AAC: "aac",
}


class MediaError(Exception):
    """Base for media library errors; status is the HTTP status to return."""

    status = 400


class TooLarge(MediaError):
    status = 413


class InvalidAudio(MediaError):
    status = 415


class DuplicateTrack(MediaError):
    status = 409

    def __init__(self, track_id: int):
        super().__init__(f"This file is already in the library (track {track_id})")
        self.track_id = track_id


class StorageFull(MediaError):
    status = 507


@dataclass
class Probe:
    format: str
    duration: float
    bitrate: Optional[int]
    sample_rate: Optional[int]
    channels: Optional[int]
    title: Optional[str]
    artist: Optional[str]
    album: Optional[str]
    genre: Optional[str]


def _first(tags, key: str, limit: int) -> Optional[str]:
    if not tags:
        return None
    try:
        value = tags.get(key)
    except (KeyError, ValueError):
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] or None


def probe(path: Path) -> Probe:
    """Identify and describe an audio file, or raise InvalidAudio."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception as e:  # mutagen raises many error types on garbage input
        raise InvalidAudio(f"Not a readable audio file: {e}") from e
    if audio is None:
        raise InvalidAudio("Not a recognized audio file")

    fmt = next((ext for cls, ext in FORMATS.items() if isinstance(audio, cls)), None)
    if fmt is None:
        raise InvalidAudio(f"Unsupported audio type: {type(audio).__name__}")
    if fmt not in settings.media_allowed_formats_list:
        raise InvalidAudio(f"Format '{fmt}' is not allowed on this server")

    info = audio.info
    duration = float(getattr(info, "length", 0) or 0)
    if duration <= 0:
        raise InvalidAudio("File has no playable audio")

    tags = audio.tags
    return Probe(
        format=fmt,
        duration=duration,
        bitrate=getattr(info, "bitrate", None) or None,
        sample_rate=getattr(info, "sample_rate", None) or None,
        channels=getattr(info, "channels", None) or None,
        title=_first(tags, "title", 500),
        artist=_first(tags, "artist", 500),
        album=_first(tags, "album", 500),
        genre=_first(tags, "genre", 255),
    )


def _clean_name(name: Optional[str]) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    return (base or "upload")[:255]


def _storage_error(e: OSError) -> MediaError:
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return StorageFull("Not enough storage space for this station (quota reached)")
    return MediaError(f"Could not store the file: {e.strerror or e}")


class MediaService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def track_path(tenant: Tenant, station: Station, track: Track) -> Path:
        return station_music_dir(tenant, station) / track.stored_filename

    async def add_track(
        self,
        tenant: Tenant,
        station: Station,
        upload: BinaryIO,
        filename: Optional[str],
    ) -> Track:
        music = station_music_dir(tenant, station)
        staging = music.parent / ".incoming"
        max_bytes = settings.media_max_upload_size_mb * 1024 * 1024

        try:
            staging.mkdir(parents=True, exist_ok=True)
            music.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise _storage_error(e) from e

        tmp = staging / f"{uuid.uuid4().hex}.part"
        try:
            sha, size = await run_in_threadpool(self._receive, upload, tmp, max_bytes)
            info = await run_in_threadpool(probe, tmp)

            existing = await self.db.scalar(
                select(Track.id).where(
                    Track.station_id == station.id, Track.sha256 == sha
                )
            )
            if existing is not None:
                raise DuplicateTrack(existing)

            stored = f"{sha[:24]}.{info.format}"
            dest = music / stored
            try:
                os.chmod(tmp, 0o640)
                os.replace(tmp, dest)  # atomic: Liquidsoap only ever sees whole files
            except OSError as e:
                raise _storage_error(e) from e
        finally:
            tmp.unlink(missing_ok=True)

        track = Track(
            station_id=station.id,
            stored_filename=stored,
            original_filename=_clean_name(filename),
            sha256=sha,
            size_bytes=size,
            format=info.format,
            duration_seconds=info.duration,
            bitrate=info.bitrate,
            sample_rate=info.sample_rate,
            channels=info.channels,
            title=info.title,
            artist=info.artist,
            album=info.album,
            genre=info.genre,
        )
        self.db.add(track)
        try:
            await self.db.commit()
        except IntegrityError as e:
            # Concurrent upload of the same file won the race. The file on disk
            # is identical content, now owned by that row: leave it.
            await self.db.rollback()
            winner = await self.db.scalar(
                select(Track.id).where(
                    Track.station_id == station.id, Track.sha256 == sha
                )
            )
            raise DuplicateTrack(winner or 0) from e
        except BaseException:
            await self.db.rollback()
            dest.unlink(missing_ok=True)
            raise
        await self.db.refresh(track)
        return track

    @staticmethod
    def _receive(upload: BinaryIO, tmp: Path, max_bytes: int) -> tuple[str, int]:
        """Copy the upload to tmp, hashing and enforcing the size limit."""
        h = hashlib.sha256()
        size = 0
        try:
            with open(tmp, "wb") as out:
                while chunk := upload.read(CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        raise TooLarge(
                            f"File exceeds the {settings.media_max_upload_size_mb} MB limit"
                        )
                    h.update(chunk)
                    out.write(chunk)
        except OSError as e:
            raise _storage_error(e) from e
        if size == 0:
            raise InvalidAudio("Empty file")
        return h.hexdigest(), size

    async def list_tracks(
        self, station_id: int, q: Optional[str] = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Track], int]:
        base = select(Track).where(Track.station_id == station_id)
        if q:
            like = f"%{q}%"
            base = base.where(
                or_(
                    Track.title.ilike(like),
                    Track.artist.ilike(like),
                    Track.album.ilike(like),
                    Track.original_filename.ilike(like),
                )
            )
        total = await self.db.scalar(select(func.count()).select_from(base.subquery()))
        rows = await self.db.scalars(
            base.order_by(Track.artist.nulls_last(), Track.title.nulls_last(), Track.id)
            .limit(limit)
            .offset(offset)
        )
        return list(rows), total or 0

    async def get_track(self, station_id: int, track_id: int) -> Optional[Track]:
        track = await self.db.get(Track, track_id)
        if track is None or track.station_id != station_id:
            return None
        return track

    async def delete_track(
        self, tenant: Tenant, station: Station, track: Track
    ) -> None:
        """Remove the row, then the file (off rotation as soon as it's gone)."""
        path = self.track_path(tenant, station, track)
        await self.db.delete(track)
        await self.db.commit()
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Row is gone; a leftover file only means it may still play until
            # someone removes it. Don't fail the request over it.
            pass
