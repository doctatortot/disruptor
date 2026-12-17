"""
Authentication API Tests
"""

import pytest
from httpx import AsyncClient


@pytest.mark.api
@pytest.mark.auth
class TestAuthAPI:
    """Test authentication endpoints"""

    @pytest.mark.asyncio
    async def test_login_success(self, client: AsyncClient, sample_user):
        """Test successful login"""
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "test-tenant",
                "email": "test@example.com",
                "password": "testpassword123",
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"

    @pytest.mark.asyncio
    async def test_login_invalid_password(self, client: AsyncClient, sample_user):
        """Test login with invalid password"""
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "test-tenant",
                "email": "test@example.com",
                "password": "wrongpassword",
            },
        )

        assert response.status_code == 401
        assert "Incorrect tenant, email or password" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_login_nonexistent_user(self, client: AsyncClient):
        """Test login with non-existent user"""
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "test-tenant",
                "email": "nonexistent@example.com",
                "password": "password123",
            },
        )

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_refresh_token(self, client: AsyncClient, sample_user):
        """Test token refresh"""
        # First, login to get tokens
        login_response = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "test-tenant",
                "email": "test@example.com",
                "password": "testpassword123",
            },
        )

        assert login_response.status_code == 200
        refresh_token = login_response.json()["refresh_token"]

        # Now refresh the token
        refresh_response = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
        )

        assert refresh_response.status_code == 200
        data = refresh_response.json()
        assert "access_token" in data

    @pytest.mark.asyncio
    async def test_logout(self, client: AsyncClient):
        """Test logout endpoint"""
        response = await client.post("/api/v1/auth/logout")

        assert response.status_code == 200
        assert "logged out" in response.json()["message"].lower()


class TestTenantScopedLogin:
    """Emails are unique per tenant, so login must be scoped to a tenant."""

    @staticmethod
    async def _user(db_session, slug, email, password, active=True):
        from app.core.security import get_password_hash
        from app.db.models.tenant import Tenant
        from app.db.models.user import User

        tenant = Tenant(
            slug=slug,
            name=slug,
            storage_quota_gb=1,
            max_stations=1,
            is_active=active,
        )
        db_session.add(tenant)
        await db_session.flush()
        user = User(
            tenant_id=tenant.id,
            email=email,
            hashed_password=get_password_hash(password),
            is_active=True,
        )
        db_session.add(user)
        await db_session.flush()
        return user

    @pytest.mark.asyncio
    async def test_same_email_in_two_tenants_logs_into_the_right_one(
        self, client: AsyncClient, db_session
    ):
        a = await self._user(db_session, "alpha", "bob@example.com", "AlphaPass!123")
        b = await self._user(db_session, "beta", "bob@example.com", "BetaPass!4567")

        for slug, pw, expected in (
            ("alpha", "AlphaPass!123", a),
            ("beta", "BetaPass!4567", b),
        ):
            r = await client.post(
                "/api/v1/auth/login",
                json={"tenant": slug, "email": "bob@example.com", "password": pw},
            )
            assert r.status_code == 200, r.text
            me = await client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {r.json()['access_token']}"},
            )
            assert me.json()["id"] == expected.id
            assert me.json()["tenant_id"] == expected.tenant_id

    @pytest.mark.asyncio
    async def test_other_tenants_password_is_rejected(
        self, client: AsyncClient, db_session
    ):
        await self._user(db_session, "alpha", "bob@example.com", "AlphaPass!123")
        await self._user(db_session, "beta", "bob@example.com", "BetaPass!4567")
        r = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "alpha",
                "email": "bob@example.com",
                "password": "BetaPass!4567",
            },
        )
        assert r.status_code == 401

    @pytest.mark.asyncio
    async def test_unknown_tenant_is_rejected(self, client: AsyncClient, sample_user):
        r = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "no-such-tenant",
                "email": "test@example.com",
                "password": "testpassword123",
            },
        )
        assert r.status_code == 401

    @pytest.mark.asyncio
    async def test_inactive_tenant_is_rejected(self, client: AsyncClient, db_session):
        await self._user(
            db_session, "gone", "x@example.com", "GonePass!1234", active=False
        )
        r = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant": "gone",
                "email": "x@example.com",
                "password": "GonePass!1234",
            },
        )
        assert r.status_code == 401

    @pytest.mark.asyncio
    async def test_tenant_is_required(self, client: AsyncClient, sample_user):
        r = await client.post(
            "/api/v1/auth/login",
            json={"email": "test@example.com", "password": "testpassword123"},
        )
        assert r.status_code == 422
