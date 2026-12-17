"""Icecast mount points: namespaced per tenant, unique across the shared server."""

import pytest
from httpx import AsyncClient

STATIONS = "/api/v1/stations"


async def _create(client, headers, short_name, mount=None):
    body = {"name": short_name.title(), "short_name": short_name}
    if mount is not None:
        body["icecast_mount_point"] = mount
    return await client.post(STATIONS, headers=headers, json=body)


@pytest.mark.asyncio
async def test_default_mount_is_namespaced_by_tenant(
    client: AsyncClient, admin_auth_headers
):
    r = await _create(client, admin_auth_headers, "main")
    assert r.status_code == 201, r.text
    assert r.json()["icecast_mount_point"] == "/test-tenant/main"


@pytest.mark.asyncio
async def test_same_short_name_in_two_tenants_gets_distinct_mounts(
    client: AsyncClient, admin_auth_headers, db_session
):
    from app.db.models.station import Station
    from app.db.models.tenant import Tenant

    other = Tenant(slug="other", name="Other", storage_quota_gb=1, max_stations=1)
    db_session.add(other)
    await db_session.flush()
    db_session.add(
        Station(
            tenant_id=other.id,
            name="Other Main",
            short_name="main",
            liquidsoap_port=50001,
            harbor_port=50002,
            icecast_mount_point="/other/main",
        )
    )
    await db_session.flush()

    r = await _create(client, admin_auth_headers, "main")
    assert r.status_code == 201, r.text
    assert r.json()["icecast_mount_point"] == "/test-tenant/main"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mount",
    [
        "/main",
        "/other/main",
        "/test-tenant/",
        "/test-tenant-evil/x",
        "/test-tenant/a b",
    ],
)
async def test_custom_mount_outside_namespace_or_malformed_is_rejected(
    client: AsyncClient, admin_auth_headers, mount
):
    r = await _create(client, admin_auth_headers, "custom", mount=mount)
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_custom_mount_inside_namespace_is_accepted(
    client: AsyncClient, admin_auth_headers
):
    r = await _create(client, admin_auth_headers, "live", mount="/test-tenant/live.mp3")
    assert r.status_code == 201, r.text
    assert r.json()["icecast_mount_point"] == "/test-tenant/live.mp3"


@pytest.mark.asyncio
async def test_duplicate_mount_is_rejected_on_create_and_update(
    client: AsyncClient, admin_auth_headers
):
    a = await _create(client, admin_auth_headers, "one", mount="/test-tenant/stream")
    assert a.status_code == 201, a.text
    dup = await _create(client, admin_auth_headers, "two", mount="/test-tenant/stream")
    assert dup.status_code == 400
    assert "already in use" in dup.json()["detail"]

    b = await _create(client, admin_auth_headers, "three")
    assert b.status_code == 201, b.text
    r = await client.patch(
        f"{STATIONS}/{b.json()['id']}",
        headers=admin_auth_headers,
        json={"icecast_mount_point": "/test-tenant/stream"},
    )
    assert r.status_code == 400

    # Re-saving a station's own mount is not a conflict.
    r = await client.patch(
        f"{STATIONS}/{a.json()['id']}",
        headers=admin_auth_headers,
        json={"icecast_mount_point": "/test-tenant/stream"},
    )
    assert r.status_code == 200, r.text
