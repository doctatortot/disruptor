"""
API guard rails: fixed short names, station files moved aside (never
destroyed) on delete, and admins who can't lock themselves out or touch
superusers.
"""

from pathlib import Path

import pytest
from httpx import AsyncClient

from app.config import settings
from app.db.models.station import Station
from app.db.models.user import User
from app.services import stream_service


def _stations_root(tenant) -> Path:
    return Path(settings.media_base_path) / tenant.slug / "stations"


def _seed_files(tenant, short_name: str) -> Path:
    music = _stations_root(tenant) / short_name / "music"
    music.mkdir(parents=True)
    (music / "old-song.mp3").write_bytes(b"old audio")
    return music


# -- short name --------------------------------------------------------------


@pytest.mark.asyncio
async def test_short_name_cannot_be_renamed(
    client: AsyncClient, admin_auth_headers, sample_station
):
    url = f"/api/v1/stations/{sample_station.id}"
    r = await client.patch(
        url, headers=admin_auth_headers, json={"short_name": "renamed"}
    )
    assert r.status_code == 400 and "can't be changed" in r.json()["detail"]
    # Sending the current value (e.g. a client PATCHing the whole object) is fine.
    r = await client.patch(
        url,
        headers=admin_auth_headers,
        json={"short_name": sample_station.short_name, "name": "Still Here"},
    )
    assert r.status_code == 200 and r.json()["name"] == "Still Here"


# -- station files on delete / create ----------------------------------------


@pytest.mark.asyncio
async def test_delete_moves_files_aside_and_new_station_starts_empty(
    client: AsyncClient, admin_auth_headers, sample_tenant, sample_station
):
    _seed_files(sample_tenant, sample_station.short_name)
    r = await client.delete(
        f"/api/v1/stations/{sample_station.id}", headers=admin_auth_headers
    )
    assert r.status_code == 204

    root = _stations_root(sample_tenant)
    assert not (root / sample_station.short_name).exists()
    kept = list(
        (root / ".deleted").glob(f"{sample_station.short_name}-{sample_station.id}-*")
    )
    assert (
        len(kept) == 1
        and (kept[0] / "music" / "old-song.mp3").read_bytes() == b"old audio"
    )

    r = await client.post(
        "/api/v1/stations",
        headers=admin_auth_headers,
        json={"name": "Again", "short_name": sample_station.short_name},
    )
    assert r.status_code == 201
    assert not (root / sample_station.short_name).exists()  # nothing old to play


@pytest.mark.asyncio
async def test_create_moves_leftover_folder_aside(
    client: AsyncClient, admin_auth_headers, sample_tenant
):
    # A station deleted before this fix left its folder behind.
    _seed_files(sample_tenant, "reused")
    r = await client.post(
        "/api/v1/stations",
        headers=admin_auth_headers,
        json={"name": "Reused", "short_name": "reused"},
    )
    assert r.status_code == 201
    root = _stations_root(sample_tenant)
    assert not (root / "reused").exists()
    assert len(list((root / ".deleted").glob("reused-orphan-*"))) == 1


@pytest.mark.asyncio
async def test_delete_refused_if_files_cannot_be_moved(
    client: AsyncClient,
    admin_auth_headers,
    sample_tenant,
    sample_station,
    db_session,
    monkeypatch,
):
    station_id = sample_station.id
    music = _seed_files(sample_tenant, sample_station.short_name)

    def boom(src, dst):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(stream_service.os, "rename", boom)
    r = await client.delete(
        f"/api/v1/stations/{station_id}", headers=admin_auth_headers
    )
    assert r.status_code == 503 and "read-only" in r.json()["detail"]
    db_session.expire_all()
    assert await db_session.get(Station, station_id) is not None
    assert music.exists()


@pytest.mark.asyncio
async def test_delete_station_without_files_still_works(
    client: AsyncClient, admin_auth_headers, sample_station
):
    r = await client.delete(
        f"/api/v1/stations/{sample_station.id}", headers=admin_auth_headers
    )
    assert r.status_code == 204


# -- users ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"is_tenant_admin": False}, {"is_active": False}])
async def test_admin_cannot_demote_or_disable_self(
    client: AsyncClient, admin_auth_headers, sample_admin_user, db_session, change
):
    r = await client.patch(
        f"/api/v1/users/{sample_admin_user.id}", headers=admin_auth_headers, json=change
    )
    assert r.status_code == 400 and "yourself" in r.json()["detail"]
    await db_session.refresh(sample_admin_user)
    assert sample_admin_user.is_tenant_admin and sample_admin_user.is_active


@pytest.mark.asyncio
async def test_admin_can_still_edit_own_details(
    client: AsyncClient, admin_auth_headers, sample_admin_user
):
    r = await client.patch(
        f"/api/v1/users/{sample_admin_user.id}",
        headers=admin_auth_headers,
        json={"full_name": "New Name", "is_tenant_admin": True, "is_active": True},
    )
    assert r.status_code == 200 and r.json()["full_name"] == "New Name"


@pytest.mark.asyncio
async def test_tenant_admin_cannot_touch_superuser(
    client: AsyncClient, admin_auth_headers, sample_tenant, db_session
):
    root = User(
        tenant_id=sample_tenant.id,
        email="root@example.com",
        hashed_password="x",
        is_superuser=True,
    )
    db_session.add(root)
    await db_session.flush()

    r = await client.patch(
        f"/api/v1/users/{root.id}",
        headers=admin_auth_headers,
        json={"is_active": False},
    )
    assert r.status_code == 403
    r = await client.delete(f"/api/v1/users/{root.id}", headers=admin_auth_headers)
    assert r.status_code == 403
    await db_session.refresh(root)
    assert root.is_active


@pytest.mark.asyncio
async def test_admin_can_still_demote_someone_else(
    client: AsyncClient, admin_auth_headers, sample_tenant, db_session
):
    other = User(
        tenant_id=sample_tenant.id,
        email="other-admin@example.com",
        hashed_password="x",
        is_tenant_admin=True,
    )
    db_session.add(other)
    await db_session.flush()
    r = await client.patch(
        f"/api/v1/users/{other.id}",
        headers=admin_auth_headers,
        json={"is_tenant_admin": False},
    )
    assert r.status_code == 200 and r.json()["is_tenant_admin"] is False
