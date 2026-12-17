"""
Stream Service

Drives one Liquidsoap process per station (systemd template unit
disruptor-liquidsoap@<id>.service) that streams to the shared Icecast.

Design: install/liquidsoap/station.liq is a single static template. This
service only writes a per-station JSON config the template reads at startup.
Station names and descriptions are never rendered into Liquidsoap code,
because Liquidsoap strings interpolate "#{...}" and would execute them.
"""

import json
import os
import socket
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from app.config import settings
from app.db.models.station import Station
from app.db.models.tenant import Tenant

Action = Literal["start", "stop", "restart"]

HARBOR_MOUNT = "/live"
HARBOR_USER = "source"


class StreamError(Exception):
    """Raised when the stream for a station cannot be configured or controlled."""


class StationFilesError(Exception):
    """A station's folder could not be moved aside."""


def stations_root(tenant: Tenant) -> Path:
    """Folder holding every station folder of a tenant (inside its dataset)."""
    return Path(settings.media_base_path) / tenant.slug / "stations"


def station_dir(tenant: Tenant, short_name: str) -> Path:
    return stations_root(tenant) / short_name


def station_music_dir(tenant: Tenant, station: Station) -> Path:
    """Directory the station's automation plays from (inside the tenant dataset)."""
    return station_dir(tenant, station.short_name) / "music"


def retire_station_files(tenant: Tenant, short_name: str, label: str) -> Path | None:
    """
    Move a station's folder to stations/.deleted/<short_name>-<label>-<UTC time>.

    Media is never destroyed from the app (same rule as tenant deletion): the
    folder is only moved out of the way, so a later station with the same
    short name starts empty instead of playing the old files. An operator can
    remove .deleted/ deliberately. Returns the new path, or None if there was
    no folder. Raises StationFilesError if it can't be moved.
    """
    src = station_dir(tenant, short_name)
    if not src.exists() and not src.is_symlink():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = stations_root(tenant) / ".deleted" / f"{short_name}-{label}-{stamp}"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dest)  # same filesystem (the tenant dataset): atomic
    except OSError as e:
        raise StationFilesError(
            f"Could not move the station's files out of the way: {e}"
        ) from e
    return dest


def listen_url(station: Station) -> str:
    base = settings.icecast_public_url or (
        f"http://{settings.icecast_host}:{settings.icecast_port}"
    )
    return base.rstrip("/") + station.icecast_mount_point


class StreamService:
    """Configure and control a station's Liquidsoap stream."""

    def __init__(self, config_dir: str | None = None):
        self.config_dir = Path(config_dir or settings.liquidsoap_config_dir)

    # -- config -----------------------------------------------------------

    def config_path(self, station: Station) -> Path:
        return self.config_dir / f"station_{station.id}.json"

    def control_socket(self, station: Station) -> Path:
        return Path(settings.liquidsoap_runtime_dir) / f"station_{int(station.id)}.sock"

    # -- control socket (now playing, skip) ----------------------------------

    def command(self, station: Station, cmd: str, timeout: float = 3.0) -> str:
        """
        Run one command on the station's Liquidsoap control socket and return
        its reply (Liquidsoap ends each reply with an END line).
        """
        path = str(self.control_socket(station))
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(path)
                s.sendall(cmd.encode() + b"\n")
                buf = b""
                while not (buf.endswith(b"END\r\n") or buf.endswith(b"END\n")):
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    if len(buf) > 65536:
                        raise StreamError("Control socket reply too large")
                    buf += chunk
                try:
                    s.sendall(b"quit\n")
                except OSError:
                    pass
        except (OSError, socket.timeout) as e:
            raise StreamError(f"Station control socket unavailable: {e}") from e
        reply = buf.decode(errors="replace")
        return reply.rsplit("END", 1)[0].strip()

    def now_playing(self, station: Station) -> dict | None:
        """What's on air, or None if the station can't be asked."""
        try:
            data = json.loads(self.command(station, "nowplaying"))
        except (StreamError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        return {
            "source": data.get("source") or "silence",
            "title": data.get("title") or None,
            "artist": data.get("artist") or None,
            "album": data.get("album") or None,
            "remaining_seconds": (
                round(data["remaining"], 1)
                if isinstance(data.get("remaining"), (int, float))
                and data["remaining"] >= 0
                else None
            ),
        }

    def skip(self, station: Station) -> str:
        """'skipped', 'live' (a DJ is on air) or 'nothing' (silence)."""
        result = self.command(station, "skip")
        if result not in ("skipped", "live", "nothing"):
            raise StreamError(f"Unexpected reply from station: {result[:100]!r}")
        return result

    def build_config(self, tenant: Tenant, station: Station) -> dict:
        """The exact JSON object station.liq expects (keep the two in sync)."""
        return {
            "station_id": station.id,
            "name": station.name,
            "description": station.description or "",
            "mount": station.icecast_mount_point,
            "music_dir": str(station_music_dir(tenant, station)),
            "control_socket": str(self.control_socket(station)),
            "icecast": {
                "host": settings.icecast_host,
                "port": settings.icecast_port,
                "password": settings.icecast_source_password,
            },
            "harbor": {
                "port": station.harbor_port,
                "mount": HARBOR_MOUNT,
                "password": station.harbor_password,
            },
        }

    def write_config(self, tenant: Tenant, station: Station) -> Path:
        """
        Write the station's config atomically with mode 0600 (it holds the
        Icecast source password and the harbor password), and make sure the
        music directory exists.
        """
        path = self.config_path(station)
        data = json.dumps(self.build_config(tenant, station), indent=2) + "\n"
        try:
            station_music_dir(tenant, station).mkdir(parents=True, exist_ok=True)
            self.config_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.config_dir, prefix=".station_")
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(data)
                os.chmod(tmp, 0o600)
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        except OSError as e:
            raise StreamError(f"Could not write stream config: {e}") from e
        return path

    def remove_config(self, station: Station) -> None:
        self.config_path(station).unlink(missing_ok=True)

    # -- process control ----------------------------------------------------

    def unit_name(self, station: Station) -> str:
        return settings.liquidsoap_unit_template.format(station_id=int(station.id))

    def _run(self, cmd: list[str]) -> subprocess.CompletedProcess:
        """Single choke point for systemctl (stubbed in tests)."""
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except FileNotFoundError as e:
            raise StreamError("systemctl not found on this host") from e
        except subprocess.TimeoutExpired as e:
            raise StreamError(f"Timed out running: {' '.join(cmd)}") from e

    def control(self, tenant: Tenant, station: Station, action: Action) -> str:
        """
        start/restart: (re)write the config, then act on the unit.
        stop: stop the unit (config is kept so a restart is quick).
        Returns the unit state afterwards.
        """
        if action not in ("start", "stop", "restart"):
            raise StreamError(f"Unsupported action: {action}")
        if action in ("start", "restart"):
            self.write_config(tenant, station)
        result = self._run(["systemctl", action, self.unit_name(station)])
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise StreamError(f"systemctl {action} failed: {detail}")
        return self.state(station)

    def teardown(self, station: Station) -> None:
        """
        Stop the station's stream and remove its config (station deletion).
        A unit that was never loaded counts as stopped. Any other failure
        raises, so the caller can refuse to delete a station whose Liquidsoap
        (Restart=always) would otherwise keep streaming as an orphan.
        """
        result = self._run(["systemctl", "stop", self.unit_name(station)])
        out = f"{result.stderr} {result.stdout}".lower()
        if result.returncode != 0 and "not loaded" not in out:
            raise StreamError(f"systemctl stop failed: {out.strip()}")
        self.remove_config(station)

    def state(self, station: Station) -> str:
        """systemd ActiveState: active, inactive, failed, activating, ..."""
        result = self._run(["systemctl", "is-active", self.unit_name(station)])
        # is-active exits non-zero for anything but "active"; stdout is the state.
        return (result.stdout or "").strip() or "unknown"


def get_stream_service() -> StreamService:
    """FastAPI dependency (overridden in tests)."""
    return StreamService()
