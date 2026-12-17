"""
Stream Schemas
"""

from typing import Literal, Optional

from pydantic import BaseModel


class HarborConnection(BaseModel):
    """What a DJ enters in their encoder (BUTT, Mixxx, ...) to go live."""

    host: Optional[str]
    port: int
    mount: str
    user: str
    password: str


class NowPlaying(BaseModel):
    """What's on air right now (from the station's Liquidsoap)."""

    source: Literal["live", "automation", "silence"]
    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    # Seconds left in the current track; null for live shows and when unknown.
    remaining_seconds: Optional[float] = None


class StreamStatus(BaseModel):
    station_id: int
    state: str  # systemd ActiveState: active, inactive, failed, activating, ...
    mount: str
    listen_url: str
    # Only while the stream is active; null if the station can't be asked.
    now_playing: Optional[NowPlaying] = None
    # Only for tenant admins / superusers.
    harbor: Optional[HarborConnection] = None
