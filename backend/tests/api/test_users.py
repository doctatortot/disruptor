"""
User API Tests
"""

import pytest
from httpx import AsyncClient


@pytest.mark.api
class TestUserAPI:
    """Test user management endpoints"""

    @pytest.mark.asyncio
    async def test_create_user(
        self, client: AsyncClient, admin_auth_headers, sample_tenant
    ):
        """Test creating a new user (tenant admin)"""
        response = await client.post(
            "/api/v1/users",
            headers=admin_auth_headers,
            json={
                "email": "newuser@example.com",
                "password": "NewPassword123!",
                "full_name": "New User",
                "is_tenant_admin": False,
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["email"] == "newuser@example.com"
        assert data["full_name"] == "New User"
        assert data["is_tenant_admin"] is False
        assert "hashed_password" not in data  # Password should not be returned

    @pytest.mark.asyncio
    async def test_create_user_duplicate_email(
        self, client: AsyncClient, admin_auth_headers, sample_user
    ):
        """Test creating user with duplicate email"""
        response = await client.post(
            "/api/v1/users",
            headers=admin_auth_headers,
            json={"email": sample_user.email, "password": "DuplicatePass123!"},
        )

        assert response.status_code == 400
        assert "already exists" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_list_users(
        self, client: AsyncClient, admin_auth_headers, sample_user
    ):
        """Test listing users in tenant"""
        response = await client.get("/api/v1/users", headers=admin_auth_headers)

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_get_current_user(
        self, client: AsyncClient, auth_headers, sample_user
    ):
        """Test getting current user info"""
        response = await client.get("/api/v1/users/me", headers=auth_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["email"] == sample_user.email
        assert data["id"] == sample_user.id

    @pytest.mark.asyncio
    async def test_update_current_user(self, client: AsyncClient, auth_headers):
        """Test updating current user"""
        response = await client.patch(
            "/api/v1/users/me",
            headers=auth_headers,
            json={"full_name": "Updated Name"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["full_name"] == "Updated Name"

    @pytest.mark.asyncio
    async def test_create_user_requires_admin(self, client: AsyncClient, auth_headers):
        """Test that creating user requires tenant admin"""
        response = await client.post(
            "/api/v1/users",
            headers=auth_headers,
            json={
                "email": "unauthorized@example.com",
                "password": "UnauthorizedPass1!",
            },
        )

        assert response.status_code == 403
