"""Web UI: sessions, CSRF, roles, stream controls, library, and accessibility structure."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.security import create_access_token
from app.web.session import COOKIE
from tests.web.a11y import problems

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def _login_as(client: AsyncClient, user) -> None:
    client.cookies.set(
        COOKIE,
        create_access_token(
            {"sub": str(user.id), "typ": "web"}, expires_delta=timedelta(hours=1)
        ),
    )


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf" value="([0-9a-f]+)"', html)
    assert m, "page has no CSRF token"
    return m.group(1)


def _assert_accessible(html: str, where: str) -> None:
    found = problems(html)
    assert not found, f"{where}: {found}"


# -- sessions ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_anonymous_is_sent_to_login_with_next(client: AsyncClient):
    r = await client.get("/stations/5?q=x", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=/stations/5%3Fq%3Dx"


@pytest.mark.asyncio
async def test_login_page_is_accessible(client: AsyncClient):
    r = await client.get("/login")
    assert r.status_code == 200
    _assert_accessible(r.text, "login")
    assert 'autocomplete="current-password"' in r.text


@pytest.mark.asyncio
async def test_login_success_sets_safe_cookie_and_redirects(
    client: AsyncClient, sample_user
):
    r = await client.post(
        "/login",
        data={
            "tenant": "test-tenant",
            "email": "test@example.com",
            "password": "testpassword123",
            "next": "/stations/1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/stations/1"
    cookie = r.headers["set-cookie"].lower()
    assert COOKIE in cookie and "httponly" in cookie and "samesite=lax" in cookie


@pytest.mark.asyncio
async def test_bad_login_explains_and_marks_fields(client: AsyncClient, sample_user):
    r = await client.post(
        "/login",
        data={
            "tenant": "test-tenant",
            "email": "test@example.com",
            "password": "wrong-password",
        },
    )
    assert r.status_code == 401
    assert "don&#39;t match an account" in r.text or "don't match an account" in r.text
    assert 'aria-invalid="true"' in r.text and 'id="flash"' in r.text
    _assert_accessible(r.text, "login error")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "evil", ["//evil.example/x", "https://evil.example/", "/\\evil.example"]
)
async def test_login_never_redirects_off_site(client: AsyncClient, sample_user, evil):
    r = await client.post(
        "/login",
        data={
            "tenant": "test-tenant",
            "email": "test@example.com",
            "password": "testpassword123",
            "next": evil,
        },
        follow_redirects=False,
    )
    assert r.headers["location"] == "/"


@pytest.mark.asyncio
async def test_api_token_is_not_a_web_session(client: AsyncClient, sample_user):
    client.cookies.set(COOKIE, create_access_token({"sub": str(sample_user.id)}))
    r = await client.get("/", follow_redirects=False)
    assert r.status_code == 303


@pytest.mark.asyncio
async def test_logout_revokes_the_session(
    client: AsyncClient, sample_user, sample_station
):
    _login_as(client, sample_user)
    page = await client.get("/")
    old_cookie = client.cookies.get(COOKIE)
    r = await client.post(
        "/logout", data={"csrf": _csrf(page.text)}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/login"
    client.cookies.set(COOKIE, old_cookie)  # replay the old cookie
    assert (await client.get("/", follow_redirects=False)).status_code == 303


# -- pages and roles -----------------------------------------------------------


@pytest.mark.asyncio
async def test_stations_page_for_admin_and_user(
    client: AsyncClient, sample_admin_user, sample_user, sample_station
):
    _login_as(client, sample_admin_user)
    r = await client.get("/")
    assert r.status_code == 200 and "Test Station" in r.text and "Off air" in r.text
    assert ">Start<" in r.text
    _assert_accessible(r.text, "stations (admin)")

    _login_as(client, sample_user)
    r = await client.get("/")
    assert "Test Station" in r.text and ">Start<" not in r.text
    _assert_accessible(r.text, "stations (user)")


@pytest.mark.asyncio
async def test_station_page_admin_sees_controls_and_dj_details(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    r = await client.get(f"/stations/{sample_station.id}")
    assert r.status_code == 200
    assert "Start stream" in r.text and "Live DJ connection" in r.text
    assert sample_station.harbor_password in r.text
    assert 'aria-live="polite"' in r.text
    _assert_accessible(r.text, "station (admin)")


@pytest.mark.asyncio
async def test_station_page_user_has_no_controls_or_secrets(
    client: AsyncClient, sample_user, sample_station
):
    _login_as(client, sample_user)
    r = await client.get(f"/stations/{sample_station.id}")
    assert r.status_code == 200
    assert "Start stream" not in r.text and "Live DJ connection" not in r.text
    assert sample_station.harbor_password not in r.text
    assert 'enctype="multipart/form-data"' not in r.text
    _assert_accessible(r.text, "station (user)")


@pytest.mark.asyncio
async def test_other_tenants_station_is_404_page(
    client: AsyncClient, sample_admin_user, db_session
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
        liquidsoap_port=54001,
        harbor_port=54002,
        icecast_mount_point="/other/theirs",
    )
    db_session.add(st)
    await db_session.flush()

    _login_as(client, sample_admin_user)
    r = await client.get(f"/stations/{st.id}")
    assert r.status_code == 404 and "Not found" in r.text
    assert "Theirs" not in r.text
    _assert_accessible(r.text, "404")


# -- stream controls ---------------------------------------------------------


@pytest.mark.asyncio
async def test_start_needs_csrf(
    client: AsyncClient, sample_admin_user, sample_station, fake_systemd
):
    _login_as(client, sample_admin_user)
    r = await client.post(
        f"/stations/{sample_station.id}/stream/start", data={"csrf": "nope"}
    )
    assert r.status_code == 403 and "Please try again" in r.text
    assert not [c for c in fake_systemd.calls if c[1] == "start"]


@pytest.mark.asyncio
async def test_start_then_page_shows_on_air_and_focused_message(
    client: AsyncClient, sample_admin_user, sample_station, db_session
):
    _login_as(client, sample_admin_user)
    page = await client.get(f"/stations/{sample_station.id}")
    r = await client.post(
        f"/stations/{sample_station.id}/stream/start",
        data={"csrf": _csrf(page.text)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    await db_session.refresh(sample_station)
    assert sample_station.stream_enabled is True

    after = await client.get(r.headers["location"])
    assert 'id="flash"' in after.text and "The stream is starting." in after.text
    assert (
        "On air" in after.text
        and "Stop stream" in after.text
        and "Skip track" in after.text
    )
    _assert_accessible(after.text, "station after start")


@pytest.mark.asyncio
async def test_regular_user_cannot_control_even_with_csrf(
    client: AsyncClient, sample_user, sample_station, fake_systemd
):
    _login_as(client, sample_user)
    page = await client.get(f"/stations/{sample_station.id}")
    r = await client.post(
        f"/stations/{sample_station.id}/stream/start", data={"csrf": _csrf(page.text)}
    )
    assert r.status_code == 403
    assert not [c for c in fake_systemd.calls if c[1] == "start"]


@pytest.mark.asyncio
async def test_skip_when_off_air_explains(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    page = await client.get(f"/stations/{sample_station.id}")
    r = await client.post(
        f"/stations/{sample_station.id}/stream/skip",
        data={"csrf": _csrf(page.text)},
        follow_redirects=True,
    )
    assert r.status_code == 200 and "The stream isn" in r.text


# -- now playing fragment -------------------------------------------------------


@pytest.mark.asyncio
async def test_now_playing_204_when_unchanged(
    client: AsyncClient, sample_user, sample_station
):
    _login_as(client, sample_user)
    url = f"/stations/{sample_station.id}/now-playing"
    r = await client.get(url, params={"since": "off"})
    assert r.status_code == 204  # off air, and the page already says so
    r = await client.get(url, params={"since": "auto|Old|Song"})
    assert r.status_code == 200 and "Not on air." in r.text
    assert 'id="np-since" name="since" value="off"' in r.text


@pytest.mark.asyncio
async def test_now_playing_after_logout_does_not_swap(
    client: AsyncClient, sample_station
):
    r = await client.get(f"/stations/{sample_station.id}/now-playing")
    assert r.status_code == 204


# -- library -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_upload_list_search_delete(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    base = f"/stations/{sample_station.id}"
    page = await client.get(base)
    token = _csrf(page.text)

    r = await client.post(
        f"{base}/tracks",
        data={"csrf": token},
        files={"file": ("tone.mp3", (FIX / "tone.mp3").read_bytes(), "audio/mpeg")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    page = await client.get(base)
    assert "Added Fixture Tone to the library." in page.text
    assert (
        "Fixture Tone" in page.text
        and "Disruptor Tests" in page.text
        and "0:01" in page.text
    )
    _assert_accessible(page.text, "station with tracks")

    assert "Fixture Tone" in (await client.get(base, params={"q": "fixture"})).text
    assert "No tracks match" in (await client.get(base, params={"q": "zzz"})).text

    m = re.search(rf'href="({base}/tracks/(\d+)/delete)"', page.text)
    confirm = await client.get(m.group(1))
    assert confirm.status_code == 200 and "Delete Fixture Tone?" in confirm.text
    _assert_accessible(confirm.text, "confirm delete")

    r = await client.post(
        m.group(1), data={"csrf": _csrf(confirm.text)}, follow_redirects=False
    )
    assert r.status_code == 303
    page = await client.get(base)
    assert "Deleted Fixture Tone." in page.text and "The library is empty." in page.text


@pytest.mark.asyncio
async def test_bad_upload_is_explained(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    base = f"/stations/{sample_station.id}"
    token = _csrf((await client.get(base)).text)
    r = await client.post(
        f"{base}/tracks",
        data={"csrf": token},
        files={"file": ("notes.mp3", b"not audio at all" * 20, "audio/mpeg")},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert "Problem:" in r.text and "Could not add notes.mp3" in r.text
