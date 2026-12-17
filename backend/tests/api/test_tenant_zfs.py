"""Tenant dataset lifecycle as the unprivileged service user (fake ZFS)."""

import pytest
from httpx import AsyncClient

DS = "disruptor-media/tenants/{}"
BODY = {"slug": "kxyz", "name": "KXYZ", "storage_quota_gb": 10, "max_stations": 2}


def _cmds(fake, verb):
    return [c for c in fake if c[:2] == ["zfs", verb]]


@pytest.mark.asyncio
async def test_non_root_create_is_mounted_by_root_unit(
    client: AsyncClient, superuser_auth_headers, fake_zfs
):
    fake_zfs.as_root = False  # what the delegated service user gets on Linux
    r = await client.post("/api/v1/tenants", headers=superuser_auth_headers, json=BODY)
    assert r.status_code == 201, r.text

    ds = fake_zfs.datasets[DS.format("kxyz")]
    assert ["systemctl", "start", "disruptor-zfs-mount@kxyz.service"] in fake_zfs
    assert ds["mounted"] == "yes"
    assert ds["com.disruptor:state"] == "active"
    assert ds["quota"] == "10G"


@pytest.mark.asyncio
async def test_failed_mount_leaves_pending_and_retry_resumes(
    client: AsyncClient, superuser_auth_headers, fake_zfs
):
    fake_zfs.as_root = False
    fake_zfs.mount_unit_works = False
    r = await client.post("/api/v1/tenants", headers=superuser_auth_headers, json=BODY)
    assert r.status_code == 400
    assert "could not be mounted" in r.json()["detail"]
    assert fake_zfs.datasets[DS.format("kxyz")]["com.disruptor:state"] == "pending"
    # (The service rolls the request's session back here. In this harness that
    # session also holds the fixture rows, so the retry is a separate test.)


@pytest.mark.asyncio
async def test_retry_resumes_pending_dataset_without_recreating(
    client: AsyncClient, superuser_auth_headers, fake_zfs
):
    # What a failed create leaves behind: created, unmounted, state=pending.
    fake_zfs.as_root = False
    fake_zfs.datasets[DS.format("kxyz")] = {
        "mounted": "no",
        "com.disruptor:state": "pending",
        "com.disruptor:tenant_id": "999",
    }
    creates_before = len(_cmds(fake_zfs, "create"))
    r = await client.post("/api/v1/tenants", headers=superuser_auth_headers, json=BODY)
    assert r.status_code == 201, r.text
    assert len(_cmds(fake_zfs, "create")) == creates_before  # resumed, not re-created
    ds = fake_zfs.datasets[DS.format("kxyz")]
    assert ds["com.disruptor:state"] == "active"
    assert ds["com.disruptor:tenant_id"] == str(r.json()["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["deleted", "active", None])
async def test_existing_non_pending_dataset_is_never_adopted(
    client: AsyncClient, superuser_auth_headers, fake_zfs, state
):
    # e.g. a deleted tenant's media: a new tenant reusing the slug must not get it
    props = {"mounted": "yes"}
    if state:
        props["com.disruptor:state"] = state
    fake_zfs.datasets[DS.format("kxyz")] = props
    r = await client.post("/api/v1/tenants", headers=superuser_auth_headers, json=BODY)
    assert r.status_code == 400
    assert "already exists" in r.json()["detail"]
    assert fake_zfs.datasets[DS.format("kxyz")].get("com.disruptor:state") == state


@pytest.mark.asyncio
async def test_delete_marks_dataset_deleted_and_never_destroys(
    client: AsyncClient, superuser_auth_headers, fake_zfs
):
    r = await client.post("/api/v1/tenants", headers=superuser_auth_headers, json=BODY)
    assert r.status_code == 201, r.text
    d = await client.delete(
        f"/api/v1/tenants/{r.json()['id']}", headers=superuser_auth_headers
    )
    assert d.status_code == 204, d.text
    assert fake_zfs.datasets[DS.format("kxyz")]["com.disruptor:state"] == "deleted"
    assert not _cmds(fake_zfs, "destroy")
