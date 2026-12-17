"""
Track Model

A file in a station's media library. The audio lives in the station's music
directory (which Liquidsoap plays from); this row holds what was read from it.
"""

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.station import Station


class Track(Base, TimestampMixin):
    __tablename__ = "tracks"
    __table_args__ = (
        # The same audio uploaded twice to one station is a duplicate.
        UniqueConstraint("station_id", "sha256", name="uq_station_track_sha256"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[int] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Storage. stored_filename is derived from the content hash, never from
    # user input, so it can't traverse paths or collide.
    stored_filename: Mapped[str] = mapped_column(String(100), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Audio properties (from the file itself, not the upload's claims).
    format: Mapped[str] = mapped_column(String(10), nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    bitrate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channels: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Tags as read from the file.
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    artist: Mapped[str | None] = mapped_column(String(500), nullable=True)
    album: Mapped[str | None] = mapped_column(String(500), nullable=True)
    genre: Mapped[str | None] = mapped_column(String(255), nullable=True)

    station: Mapped["Station"] = relationship("Station")

    def __repr__(self) -> str:
        return (
            f"<Track(id={self.id}, station_id={self.station_id}, title={self.title!r})>"
        )
