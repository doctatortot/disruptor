"""
Track Schemas
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class TrackResponse(BaseModel):
    """A library track. Storage paths are server-side only and not exposed."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    station_id: int
    original_filename: str
    format: str
    size_bytes: int
    duration_seconds: float
    bitrate: Optional[int]
    sample_rate: Optional[int]
    channels: Optional[int]
    title: Optional[str]
    artist: Optional[str]
    album: Optional[str]
    genre: Optional[str]
    sha256: str
    created_at: datetime


class TrackList(BaseModel):
    items: List[TrackResponse]
    total: int
    limit: int
    offset: int
