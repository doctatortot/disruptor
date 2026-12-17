"""POST /tenants/{id}/admins: how a new tenant gets its first admin."""

import pytest
from httpx import AsyncClient

ADMIN = {
    "email": "first@example.com",
    "password": "F1rst!Admin-Pass",
    "full_name": "First",
}


@pytest.mark.asyncio
async def test_superuser_creates_first_admin_who_can_log_in_and_manage(
    client: AsyncClient, superuser_auth_headers, sample_tenant
):
    r = await client.post(
        f"/api/v1/tenants/{sample_tenant.id}/admins",
        headers=superuser_auth_headers,
        json={**ADMIN, "is_tenant_admin": False},  # forced to True regardless
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["tenant_id"] == sample_tenant.id
    assert body["is_tenant_admin"] is True
    assert body["is_superuser"] is False

    login = await client.post(
        "/api/v1/auth/login",
        json={
            "tenant": sample_tenant.slug,
            "email": ADMIN["email"],
            "password": ADMIN["password"],
        },
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # The new admin can manage their own tenant.
    created = await client.post(
        "/api/v1/users",
        headers=headers,
        json={"email": "staff@example.com", "password": "St4ff!Password"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["tenant_id"] == sample_tenant.id


@pytest.mark.asyncio
async def test_non_superuser_is_forbidden(
    client: AsyncClient, admin_auth_headers, sample_tenant
):
    r = await client.post(
        f"/api/v1/tenants/{sample_tenant.id}/admins",
        headers=admin_auth_headers,
        json=ADMIN,
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_unknown_tenant_is_404(client: AsyncClient, superuser_auth_headers):
    r = await client.post(
        "/api/v1/tenants/999999/admins", headers=superuser_auth_headers, json=ADMIN
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_duplicate_admin_email_in_tenant_is_400(
    client: AsyncClient, superuser_auth_headers, sample_tenant
):
    url = f"/api/v1/tenants/{sample_tenant.id}/admins"
    assert (
        await client.post(url, headers=superuser_auth_headers, json=ADMIN)
    ).status_code == 201
    dup = await client.post(url, headers=superuser_auth_headers, json=ADMIN)
    assert dup.status_code == 400
