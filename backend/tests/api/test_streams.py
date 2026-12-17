"""Station stream control: config generation + systemd unit control (faked)."""

import json
import os
import re
import stat
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.config import settings

UNIT = "disruptor-liquidsoap@{}.service"
TEMPLATE = (
    Path(__file__).resolve().parents[3] / "install" / "liquidsoap" / "station.liq"
)


def _cfg_path(station_id: int) -> Path:
    return Path(settings.liquidsoap_config_dir) / f"station_{station_id}.json"


@pytest.mark.asyncio
async def test_start_writes_private_config_and_starts_unit(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant, fake_systemd
):
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/start", headers=admin_auth_headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "active"
    assert body["mount"] == "/test"
    assert body["listen_url"].endswith("/test")
    assert body["harbor"]["port"] == sample_station.harbor_port
    assert body["harbor"]["mount"] == "/live"
    assert body["harbor"]["password"] == sample_station.harbor_password

    unit = UNIT.format(sample_station.id)
    assert ["systemctl", "start", unit] in fake_systemd.calls

    path = _cfg_path(sample_station.id)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600  # holds source passwords
    cfg = json.loads(path.read_text())
    assert cfg["station_id"] == sample_station.id
    assert cfg["mount"] == "/test"
    assert cfg["control_socket"].endswith(f"/station_{sample_station.id}.sock")
    assert "telnet_port" not in cfg  # control is a 0600 Unix socket, never TCP
    assert cfg["harbor"]["password"] == sample_station.harbor_password
    assert cfg["icecast"]["password"] == settings.icecast_source_password
    music = Path(cfg["music_dir"])
    assert music == (
        Path(settings.media_base_path)
        / sample_tenant.slug
        / "stations"
        / sample_station.short_name
        / "music"
    )
    assert music.is_dir()


@pytest.mark.asyncio
async def test_stop_and_restart_rewrites_config(
    client: AsyncClient, admin_auth_headers, sample_station
):
    base = f"/api/v1/stations/{sample_station.id}"
    assert (
        await client.post(f"{base}/stream/start", headers=admin_auth_headers)
    ).status_code == 200

    stop = await client.post(f"{base}/stream/stop", headers=admin_auth_headers)
    assert stop.status_code == 200 and stop.json()["state"] == "inactive"

    renamed = await client.patch(
        base, headers=admin_auth_headers, json={"name": "Renamed FM"}
    )
    assert renamed.status_code == 200, renamed.text
    restart = await client.post(f"{base}/stream/restart", headers=admin_auth_headers)
    assert restart.status_code == 200 and restart.json()["state"] == "active"
    assert json.loads(_cfg_path(sample_station.id).read_text())["name"] == "Renamed FM"


@pytest.mark.asyncio
async def test_regular_user_sees_state_but_not_dj_credentials(
    client: AsyncClient, auth_headers, sample_station
):
    r = await client.get(
        f"/api/v1/stations/{sample_station.id}/stream", headers=auth_headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "inactive"
    assert r.json()["harbor"] is None

    start = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/start", headers=auth_headers
    )
    assert start.status_code == 403


@pytest.mark.asyncio
async def test_other_tenants_station_is_forbidden(
    client: AsyncClient, admin_auth_headers, db_session
):
    from app.db.models.station import Station
    from app.db.models.tenant import Tenant

    other = Tenant(slug="other", name="Other", storage_quota_gb=1, max_stations=1)
    db_session.add(other)
    await db_session.flush()
    st = Station(
        tenant_id=other.id,
        name="Theirs",
        short_name="theirs",
        liquidsoap_port=51001,
        harbor_port=51002,
        icecast_mount_point="/other/theirs",
    )
    db_session.add(st)
    await db_session.flush()

    for method, url in (
        ("get", f"/api/v1/stations/{st.id}/stream"),
        ("post", f"/api/v1/stations/{st.id}/stream/start"),
    ):
        r = await getattr(client, method)(url, headers=admin_auth_headers)
        assert r.status_code == 403, (url, r.text)


@pytest.mark.asyncio
async def test_unknown_action_and_inactive_station(
    client: AsyncClient, admin_auth_headers, sample_station, db_session
):
    base = f"/api/v1/stations/{sample_station.id}/stream"
    assert (
        await client.post(f"{base}/reboot", headers=admin_auth_headers)
    ).status_code == 422

    sample_station.is_active = False
    await db_session.flush()
    r = await client.post(f"{base}/start", headers=admin_auth_headers)
    assert r.status_code == 409
    # Stopping an inactive station is always allowed.
    assert (
        await client.post(f"{base}/stop", headers=admin_auth_headers)
    ).status_code != 409


@pytest.mark.asyncio
async def test_start_and_stop_record_intent_for_boot_resume(
    client: AsyncClient, admin_auth_headers, sample_station, db_session
):
    base = f"/api/v1/stations/{sample_station.id}/stream"
    assert sample_station.stream_enabled is False

    assert (
        await client.post(f"{base}/start", headers=admin_auth_headers)
    ).status_code == 200
    await db_session.refresh(sample_station)
    assert sample_station.stream_enabled is True

    assert (
        await client.post(f"{base}/stop", headers=admin_auth_headers)
    ).status_code == 200
    await db_session.refresh(sample_station)
    assert sample_station.stream_enabled is False


@pytest.mark.asyncio
async def test_failed_start_does_not_record_intent(
    client: AsyncClient, admin_auth_headers, sample_station, db_session, fake_systemd
):
    fake_systemd.fail_action = "start"
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/start", headers=admin_auth_headers
    )
    assert r.status_code == 503
    await db_session.refresh(sample_station)
    assert sample_station.stream_enabled is False


@pytest.mark.asyncio
async def test_systemctl_failure_is_503(
    client: AsyncClient, admin_auth_headers, sample_station, fake_systemd
):
    fake_systemd.fail_action = "start"
    r = await client.post(
        f"/api/v1/stations/{sample_station.id}/stream/start", headers=admin_auth_headers
    )
    assert r.status_code == 503
    assert "boom" in r.json()["detail"]


@pytest.mark.asyncio
async def test_station_response_never_includes_harbor_password(
    client: AsyncClient, admin_auth_headers, sample_station
):
    r = await client.get(
        f"/api/v1/stations/{sample_station.id}", headers=admin_auth_headers
    )
    assert r.status_code == 200
    assert "harbor_password" not in r.json()
    assert sample_station.harbor_password not in r.text


@pytest.mark.asyncio
async def test_delete_stops_stream_and_removes_config(
    client: AsyncClient, admin_auth_headers, sample_station, fake_systemd
):
    base = f"/api/v1/stations/{sample_station.id}"
    await client.post(f"{base}/stream/start", headers=admin_auth_headers)
    assert _cfg_path(sample_station.id).exists()

    r = await client.delete(base, headers=admin_auth_headers)
    assert r.status_code == 204, r.text
    assert fake_systemd.states[UNIT.format(sample_station.id)] == "inactive"
    assert not _cfg_path(sample_station.id).exists()


@pytest.mark.asyncio
async def test_delete_never_streamed_station_is_fine(
    client: AsyncClient, admin_auth_headers, sample_station
):
    # Unit was never loaded: systemctl stop says "not loaded", which is OK.
    r = await client.delete(
        f"/api/v1/stations/{sample_station.id}", headers=admin_auth_headers
    )
    assert r.status_code == 204, r.text


@pytest.mark.asyncio
async def test_delete_refused_if_stream_cannot_be_stopped(
    client: AsyncClient, admin_auth_headers, sample_station, fake_systemd
):
    base = f"/api/v1/stations/{sample_station.id}"
    await client.post(f"{base}/stream/start", headers=admin_auth_headers)
    fake_systemd.fail_action = "stop"
    r = await client.delete(base, headers=admin_auth_headers)
    assert r.status_code == 503
    assert (await client.get(base, headers=admin_auth_headers)).status_code == 200


def test_template_reads_every_config_key():
    """station.liq's JSON type annotation must cover what build_config emits."""
    from types import SimpleNamespace

    from app.services.stream_service import StreamService

    cfg = StreamService().build_config(
        SimpleNamespace(slug="t"),
        SimpleNamespace(
            id=1,
            name="n",
            description=None,
            short_name="s",
            icecast_mount_point="/t/s",
            liquidsoap_port=1,
            harbor_port=2,
            harbor_password="p",
        ),
    )
    annotation = re.search(
        r"let json\.parse \(cfg :(.*?)\) = ", TEMPLATE.read_text(), re.S
    )
    assert annotation, "station.liq no longer declares its JSON shape"
    text = annotation.group(1)

    def keys(d, prefix=""):
        for k, v in d.items():
            yield k
            if isinstance(v, dict):
                yield from keys(v, prefix + k + ".")

    missing = [k for k in keys(cfg) if not re.search(rf"\b{k}\s*:", text)]
    assert not missing, f"keys emitted but not declared in station.liq: {missing}"
