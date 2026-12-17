"""Now playing + skip over the station's Liquidsoap control socket."""

import json
import socket
import threading
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.config import settings


class FakeLiquidsoapSocket:
    """A real Unix-socket server speaking Liquidsoap's line protocol."""

    def __init__(self, path: Path, replies: dict[str, str]):
        self.path, self.replies, self.received = path, replies, []
        path.parent.mkdir(parents=True, exist_ok=True)
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                f = conn.makefile("rwb")
                for line in f:
                    cmd = line.decode().strip()
                    if cmd == "quit":
                        break
                    self.received.append(cmd)
                    reply = self.replies.get(cmd, "ERROR: unknown command")
                    f.write(reply.encode() + b"\r\nEND\r\n")
                    f.flush()

    def close(self):
        self.srv.close()


@pytest.fixture
def liq(tmp_path, monkeypatch, sample_station):
    monkeypatch.setattr(settings, "liquidsoap_runtime_dir", str(tmp_path / "run"))
    servers = []

    def make(replies):
        s = FakeLiquidsoapSocket(
            tmp_path / "run" / f"station_{sample_station.id}.sock", replies
        )
        servers.append(s)
        return s

    yield make
    for s in servers:
        s.close()


NP_AUTOMATION = json.dumps(
    {
        "source": "automation",
        "title": "Song A",
        "artist": "Artist",
        "album": "Album",
        "filename": "x.mp3",
        "remaining": 112.2069,
        "elapsed": 7.8,
    }
)
NP_LIVE = json.dumps(
    {
        "source": "live",
        "title": "",
        "artist": "",
        "album": "",
        "filename": "",
        "remaining": -1.0,
        "elapsed": 2.2,
    }
)


async def _start(client, headers, station):
    r = await client.post(
        f"/api/v1/stations/{station.id}/stream/start", headers=headers
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_stream_status_includes_now_playing(
    client: AsyncClient, auth_headers, admin_auth_headers, sample_station, liq
):
    liq({"nowplaying": NP_AUTOMATION})
    await _start(client, admin_auth_headers, sample_station)
    r = await client.get(
        f"/api/v1/stations/{sample_station.id}/stream", headers=auth_headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["now_playing"] == {
        "source": "automation",
        "title": "Song A",
        "artist": "Artist",
        "album": "Album",
        "remaining_seconds": 112.2,
    }


@pytest.mark.asyncio
async def test_live_show_has_no_remaining_time(
    client: AsyncClient, admin_auth_headers, sample_station, liq
):
    liq({"nowplaying": NP_LIVE})
    await _start(client, admin_auth_headers, sample_station)
    np = (
        await client.get(
            f"/api/v1/stations/{sample_station.id}/stream", headers=admin_auth_headers
        )
    ).json()["now_playing"]
    assert (
        np["source"] == "live"
        and np["title"] is None
        and np["remaining_seconds"] is None
    )


@pytest.mark.asyncio
async def test_unreachable_station_gives_null_now_playing_not_an_error(
    client: AsyncClient, admin_auth_headers, sample_station, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        settings, "liquidsoap_runtime_dir", str(tmp_path / "nothing-here")
    )
    await _start(client, admin_auth_headers, sample_station)
    r = await client.get(
        f"/api/v1/stations/{sample_station.id}/stream", headers=admin_auth_headers
    )
    assert r.status_code == 200
    assert r.json()["state"] == "active" and r.json()["now_playing"] is None


@pytest.mark.asyncio
async def test_stopped_stream_does_not_ask_the_station(
    client: AsyncClient, admin_auth_headers, sample_station, liq
):
    srv = liq({"nowplaying": NP_AUTOMATION})
    r = await client.get(
        f"/api/v1/stations/{sample_station.id}/stream", headers=admin_auth_headers
    )
    assert r.json()["state"] == "inactive" and r.json()["now_playing"] is None
    assert srv.received == []


@pytest.mark.asyncio
async def test_skip_returns_new_now_playing(
    client: AsyncClient, admin_auth_headers, sample_station, liq
):
    srv = liq({"skip": "skipped", "nowplaying": NP_AUTOMATION})
    await _start(client, admin_auth_headers, sample_station)
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/skip", headers=admin_auth_headers
    )
    assert r.status_code == 200, r.text
    assert "skip" in srv.received
    assert r.json()["now_playing"]["title"] == "Song A"


@pytest.mark.asyncio
@pytest.mark.parametrize("reply, detail", [("live", "live DJ"), ("nothing", "silence")])
async def test_skip_refused_for_live_and_silence(
    client: AsyncClient, admin_auth_headers, sample_station, liq, reply, detail
):
    liq({"skip": reply, "nowplaying": NP_LIVE})
    await _start(client, admin_auth_headers, sample_station)
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/skip", headers=admin_auth_headers
    )
    assert r.status_code == 409
    assert detail in r.json()["detail"]


@pytest.mark.asyncio
async def test_skip_when_stream_not_running_is_409(
    client: AsyncClient, admin_auth_headers, sample_station, liq
):
    srv = liq({"skip": "skipped"})
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/skip", headers=admin_auth_headers
    )
    assert r.status_code == 409 and "not running" in r.json()["detail"]
    assert srv.received == []


@pytest.mark.asyncio
async def test_skip_requires_tenant_admin(
    client: AsyncClient, auth_headers, admin_auth_headers, sample_station, liq
):
    srv = liq({"skip": "skipped"})
    await _start(client, admin_auth_headers, sample_station)
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/skip", headers=auth_headers
    )
    assert r.status_code == 403
    assert "skip" not in srv.received


@pytest.mark.asyncio
async def test_garbage_reply_is_503(
    client: AsyncClient, admin_auth_headers, sample_station, liq
):
    liq({"skip": "ERROR: something odd"})
    await _start(client, admin_auth_headers, sample_station)
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/skip", headers=admin_auth_headers
    )
    assert r.status_code == 503
