"""
Tenant API Tests
"""

import pytest
from httpx import AsyncClient


@pytest.mark.api
@pytest.mark.tenant
class TestTenantAPI:
    """Test tenant management endpoints"""

    @pytest.mark.asyncio
    async def test_create_tenant(
        self, client: AsyncClient, superuser_auth_headers, db_session
    ):
        """Test creating a new tenant (superuser only)"""
        response = await client.post(
            "/api/v1/tenants",
            headers=superuser_auth_headers,
            json={
                "name": "New Test Tenant",
                "slug": "new-test-tenant",
                "storage_quota_gb": 200,
                "max_stations": 10,
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "New Test Tenant"
        assert data["slug"] == "new-test-tenant"
        assert data["storage_quota_gb"] == 200
        assert data["max_stations"] == 10

    @pytest.mark.asyncio
    async def test_create_tenant_auto_slug(
        self, client: AsyncClient, superuser_auth_headers
    ):
        """Test creating tenant with auto-generated slug"""
        response = await client.post(
            "/api/v1/tenants",
            headers=superuser_auth_headers,
            json={"name": "Auto Slug Tenant", "storage_quota_gb": 100},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["slug"] == "auto-slug-tenant"

    @pytest.mark.asyncio
    async def test_create_tenant_duplicate_slug(
        self, client: AsyncClient, superuser_auth_headers, sample_tenant
    ):
        """Test creating tenant with duplicate slug"""
        response = await client.post(
            "/api/v1/tenants",
            headers=superuser_auth_headers,
            json={"name": "Duplicate Tenant", "slug": sample_tenant.slug},
        )

        assert response.status_code == 400
        assert "already exists" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_list_tenants(
        self, client: AsyncClient, superuser_auth_headers, sample_tenant
    ):
        """Test listing all tenants"""
        response = await client.get(
            "/api/v1/tenants",
            headers=superuser_auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_get_tenant_by_id(
        self, client: AsyncClient, superuser_auth_headers, sample_tenant
    ):
        """Test getting tenant by ID"""
        response = await client.get(
            f"/api/v1/tenants/{sample_tenant.id}",
            headers=superuser_auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == sample_tenant.id
        assert data["slug"] == sample_tenant.slug

    @pytest.mark.asyncio
    async def test_get_tenant_by_slug(
        self, client: AsyncClient, superuser_auth_headers, sample_tenant
    ):
        """Test getting tenant by slug"""
        response = await client.get(
            f"/api/v1/tenants/by-slug/{sample_tenant.slug}",
            headers=superuser_auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["slug"] == sample_tenant.slug

    @pytest.mark.asyncio
    async def test_update_tenant(
        self, client: AsyncClient, superuser_auth_headers, sample_tenant
    ):
        """Test updating tenant"""
        response = await client.patch(
            f"/api/v1/tenants/{sample_tenant.id}",
            headers=superuser_auth_headers,
            json={"name": "Updated Tenant Name", "max_stations": 20},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Updated Tenant Name"
        assert data["max_stations"] == 20

    @pytest.mark.asyncio
    async def test_create_tenant_requires_superuser(
        self, client: AsyncClient, auth_headers
    ):
        """Test that creating tenant requires superuser"""
        response = await client.post(
            "/api/v1/tenants",
            headers=auth_headers,
            json={"name": "Unauthorized Tenant", "slug": "unauthorized"},
        )

        assert response.status_code == 403
