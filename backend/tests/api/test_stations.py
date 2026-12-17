"""
Station API Tests
"""

import pytest
from httpx import AsyncClient


@pytest.mark.api
class TestStationAPI:
    """Test station management endpoints"""

    @pytest.mark.asyncio
    async def test_create_station(self, client: AsyncClient, admin_auth_headers):
        """Test creating a new station"""
        response = await client.post(
            "/api/v1/stations",
            headers=admin_auth_headers,
            json={
                "name": "New Test Station",
                "short_name": "new-test-station",
                "description": "A test station",
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "New Test Station"
        assert data["short_name"] == "new-test-station"
        assert data["liquidsoap_port"] >= 1234  # Auto-allocated
        assert data["harbor_port"] >= 8001  # Auto-allocated

    @pytest.mark.asyncio
    async def test_create_station_with_ports(
        self, client: AsyncClient, admin_auth_headers
    ):
        """Test creating station with specific ports"""
        response = await client.post(
            "/api/v1/stations",
            headers=admin_auth_headers,
            json={
                "name": "Port Test Station",
                "short_name": "port-test",
                "liquidsoap_port": 5000,
                "harbor_port": 9000,
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["liquidsoap_port"] == 5000
        assert data["harbor_port"] == 9000

    @pytest.mark.asyncio
    async def test_list_stations(
        self, client: AsyncClient, auth_headers, sample_station
    ):
        """Test listing stations"""
        response = await client.get("/api/v1/stations", headers=auth_headers)

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_get_station_by_id(
        self, client: AsyncClient, auth_headers, sample_station
    ):
        """Test getting station by ID"""
        response = await client.get(
            f"/api/v1/stations/{sample_station.id}", headers=auth_headers
        )

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == sample_station.id
        assert data["short_name"] == sample_station.short_name

    @pytest.mark.asyncio
    async def test_get_station_by_short_name(
        self, client: AsyncClient, auth_headers, sample_station
    ):
        """Test getting station by short name"""
        response = await client.get(
            f"/api/v1/stations/by-short-name/{sample_station.short_name}",
            headers=auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["short_name"] == sample_station.short_name

    @pytest.mark.asyncio
    async def test_update_station(
        self, client: AsyncClient, admin_auth_headers, sample_station
    ):
        """Test updating station"""
        response = await client.patch(
            f"/api/v1/stations/{sample_station.id}",
            headers=admin_auth_headers,
            json={"name": "Updated Station Name", "description": "Updated description"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Updated Station Name"
        assert data["description"] == "Updated description"

    @pytest.mark.asyncio
    async def test_delete_station(
        self, client: AsyncClient, admin_auth_headers, db_session, sample_tenant
    ):
        """Test deleting station"""
        # Create a station to delete
        from app.db.models.station import Station

        station = Station(
            tenant_id=sample_tenant.id,
            name="To Delete",
            short_name="to-delete",
            liquidsoap_port=9999,
            harbor_port=9998,
            icecast_mount_point="/to-delete",
        )
        db_session.add(station)
        await db_session.flush()
        await db_session.refresh(station)

        response = await client.delete(
            f"/api/v1/stations/{station.id}", headers=admin_auth_headers
        )

        assert response.status_code == 204

    @pytest.mark.asyncio
    async def test_get_station_stats(
        self, client: AsyncClient, auth_headers, sample_station
    ):
        """Test getting station statistics"""
        response = await client.get(
            f"/api/v1/stations/{sample_station.id}/stats", headers=auth_headers
        )

        assert response.status_code == 200
        data = response.json()
        assert "station_id" in data
        assert data["station_id"] == sample_station.id
