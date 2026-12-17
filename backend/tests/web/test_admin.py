"""Web UI management pages: add/edit stations, people, your account."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import verify_password
from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.web.session import COOKIE
from tests.web.test_web import _assert_accessible, _csrf, _login_as

GOOD_PW = "Str0ng!Passw0rd"


async def _token(client: AsyncClient, url: str) -> str:
    r = await client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return _csrf(r.text)


# -- navigation and access ------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_nav_and_entry_points(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    home = await client.get("/")
    assert 'href="/people"' in home.text and 'href="/stations/new"' in home.text
    st = await client.get(f"/stations/{sample_station.id}")
    assert f'href="/stations/{sample_station.id}/edit"' in st.text


@pytest.mark.asyncio
async def test_member_sees_no_management_and_is_refused(
    client: AsyncClient, sample_user, sample_station
):
    _login_as(client, sample_user)
    home = await client.get("/")
    assert 'href="/people"' not in home.text and 'href="/stations/new"' not in home.text
    assert 'href="/account"' in home.text
    for url in (
        "/people",
        "/people/new",
        "/stations/new",
        f"/stations/{sample_station.id}/edit",
    ):
        r = await client.get(url)
        assert r.status_code == 403, url
        _assert_accessible(r.text, f"403 {url}")
    token = await _token(client, "/account")
    r = await client.post(
        "/people/new",
        data={"csrf": token, "email": "x@example.com", "password": GOOD_PW},
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_anonymous_goes_to_login(client: AsyncClient):
    for url in ("/people", "/stations/new", "/account"):
        r = await client.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")


@pytest.mark.asyncio
async def test_changes_need_csrf(client: AsyncClient, sample_admin_user, db_session):
    _login_as(client, sample_admin_user)
    r = await client.post(
        "/stations/new", data={"csrf": "nope", "name": "X", "short_name": "x"}
    )
    assert r.status_code == 403
    assert (
        await db_session.scalar(select(Station).where(Station.short_name == "x"))
    ) is None


# -- stations ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_station(
    client: AsyncClient, sample_admin_user, sample_tenant, db_session
):
    _login_as(client, sample_admin_user)
    page = await client.get("/stations/new")
    _assert_accessible(page.text, "add station")
    assert f"/{sample_tenant.slug}/" in page.text
    r = await client.post(
        "/stations/new",
        data={
            "csrf": _csrf(page.text),
            "name": "Night Owl",
            "short_name": "night-owl",
            "description": "Late tunes",
            "mount": "",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    st = await db_session.scalar(
        select(Station).where(Station.short_name == "night-owl")
    )
    assert st and st.tenant_id == sample_tenant.id
    assert st.icecast_mount_point == f"/{sample_tenant.slug}/night-owl"
    assert r.headers["location"] == f"/stations/{st.id}"
    after = await client.get(r.headers["location"])
    assert 'id="flash"' in after.text and "Added Night Owl." in after.text


@pytest.mark.asyncio
async def test_add_station_errors_are_explained_and_linked(
    client: AsyncClient, sample_admin_user, sample_station
):
    _login_as(client, sample_admin_user)
    token = await _token(client, "/stations/new")
    r = await client.post(
        "/stations/new",
        data={
            "csrf": token,
            "name": "",
            "short_name": "Bad Name!",
            "mount": "/elsewhere/x",
        },
    )
    assert r.status_code == 400
    assert "There are 2 problems" in r.text
    assert 'href="#name"' in r.text and 'href="#short_name"' in r.text
    assert 'id="short_name-error"' in r.text and 'aria-invalid="true"' in r.text
    assert "Use only lowercase letters" in r.text
    assert 'value="Bad Name!"' in r.text  # what they typed is kept
    _assert_accessible(r.text, "add station errors")

    # Taken short name, and a mount outside the tenant prefix.
    r = await client.post(
        "/stations/new",
        data={"csrf": token, "name": "Dup", "short_name": sample_station.short_name},
    )
    assert (
        r.status_code == 400 and "already have a station with the short name" in r.text
    )
    r = await client.post(
        "/stations/new",
        data={
            "csrf": token,
            "name": "Out",
            "short_name": "out",
            "mount": "/elsewhere/x",
        },
    )
    assert (
        r.status_code == 400
        and 'href="#mount"' in r.text
        and "must start with" in r.text
    )


@pytest.mark.asyncio
async def test_station_limit_is_explained(
    client: AsyncClient, sample_admin_user, sample_tenant, sample_station, db_session
):
    sample_tenant.max_stations = 1
    await db_session.flush()
    _login_as(client, sample_admin_user)
    token = await _token(client, "/stations/new")
    r = await client.post(
        "/stations/new", data={"csrf": token, "name": "Two", "short_name": "two"}
    )
    assert r.status_code == 400 and "maximum of 1 station" in r.text


@pytest.mark.asyncio
async def test_edit_station_off_air_saves_without_touching_stream(
    client: AsyncClient, sample_admin_user, sample_station, db_session, fake_systemd
):
    _login_as(client, sample_admin_user)
    url = f"/stations/{sample_station.id}/edit"
    page = await client.get(url)
    _assert_accessible(page.text, "edit station")
    assert "fixed when the station was created" in page.text
    assert 'name="short_name"' not in page.text
    r = await client.post(
        url,
        data={
            "csrf": _csrf(page.text),
            "name": "Renamed",
            "description": "",
            "mount": sample_station.icecast_mount_point,
            "is_active": "1",
            "short_name": "sneaky",  # ignored: not editable
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    await db_session.refresh(sample_station)
    assert sample_station.name == "Renamed" and sample_station.short_name != "sneaky"
    assert not [c for c in fake_systemd.calls if c[1] in ("start", "restart", "stop")]


@pytest.mark.asyncio
async def test_edit_on_air_station_restarts_stream(
    client: AsyncClient, sample_admin_user, sample_station, fake_systemd
):
    _login_as(client, sample_admin_user)
    base = f"/stations/{sample_station.id}"
    await client.post(f"{base}/stream/start", data={"csrf": await _token(client, base)})
    token = await _token(client, f"{base}/edit")
    r = await client.post(
        f"{base}/edit",
        data={
            "csrf": token,
            "name": "New Name",
            "description": "",
            "mount": sample_station.icecast_mount_point,
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert "The stream is restarting with the new settings." in r.text
    assert [c for c in fake_systemd.calls if c[1] == "restart"]


@pytest.mark.asyncio
async def test_deactivating_on_air_station_stops_it(
    client: AsyncClient, sample_admin_user, sample_station, fake_systemd, db_session
):
    _login_as(client, sample_admin_user)
    base = f"/stations/{sample_station.id}"
    await client.post(f"{base}/stream/start", data={"csrf": await _token(client, base)})
    token = await _token(client, f"{base}/edit")
    r = await client.post(
        f"{base}/edit",
        data={
            "csrf": token,
            "name": sample_station.name,
            "description": "",
            "mount": sample_station.icecast_mount_point,
        },  # is_active unticked
        follow_redirects=True,
    )
    assert "its stream is stopped" in r.text and "This station is inactive." in r.text
    await db_session.refresh(sample_station)
    assert sample_station.is_active is False and sample_station.stream_enabled is False
    assert [c for c in fake_systemd.calls if c[1] == "stop"]


@pytest.mark.asyncio
async def test_cannot_edit_other_tenants_station(
    client: AsyncClient, sample_admin_user, db_session
):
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
    assert (await client.get(f"/stations/{st.id}/edit")).status_code == 404


# -- people --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_people_add_edit_delete(
    client: AsyncClient, sample_admin_user, sample_user, sample_tenant, db_session
):
    _login_as(client, sample_admin_user)
    page = await client.get("/people")
    assert page.status_code == 200
    assert "(you)" in page.text and f"/people/{sample_user.id}" in page.text
    _assert_accessible(page.text, "people")

    new = await client.get("/people/new")
    _assert_accessible(new.text, "add person")
    assert 'autocomplete="new-password"' in new.text
    r = await client.post(
        "/people/new",
        data={
            "csrf": _csrf(new.text),
            "email": "dj@example.com",
            "full_name": "Dee Jay",
            "password": GOOD_PW,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    dj = await db_session.scalar(select(User).where(User.email == "dj@example.com"))
    assert dj and dj.tenant_id == sample_tenant.id and not dj.is_tenant_admin
    assert "Added Dee Jay." in (await client.get("/people")).text

    edit = await client.get(f"/people/{dj.id}")
    _assert_accessible(edit.text, "edit person")
    r = await client.post(
        f"/people/{dj.id}",
        data={
            "csrf": _csrf(edit.text),
            "email": "dj@example.com",
            "full_name": "Dee Jay",
            "password": "",
            "is_tenant_admin": "1",
            "is_active": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    await db_session.refresh(dj)
    assert dj.is_tenant_admin and dj.is_active

    confirm = await client.get(f"/people/{dj.id}/delete")
    assert "Delete Dee Jay?" in confirm.text
    _assert_accessible(confirm.text, "confirm delete person")
    r = await client.post(
        f"/people/{dj.id}/delete",
        data={"csrf": _csrf(confirm.text)},
        follow_redirects=True,
    )
    assert "Deleted Dee Jay." in r.text
    db_session.expunge_all()
    assert await db_session.get(User, dj.id) is None


@pytest.mark.asyncio
async def test_add_person_errors(client: AsyncClient, sample_admin_user, sample_user):
    _login_as(client, sample_admin_user)
    token = await _token(client, "/people/new")
    r = await client.post(
        "/people/new",
        data={"csrf": token, "email": "not-an-email", "password": "short"},
    )
    assert r.status_code == 400 and "There are 2 problems" in r.text
    assert "Enter a valid email address" in r.text and 'href="#password"' in r.text
    assert "short" not in r.text.split('id="password"')[1].split(">")[0]  # never echoed
    _assert_accessible(r.text, "add person errors")

    r = await client.post(
        "/people/new",
        data={"csrf": token, "email": sample_user.email, "password": GOOD_PW},
    )
    assert r.status_code == 400 and "already has an account here" in r.text


@pytest.mark.asyncio
async def test_admin_resets_password_and_disables(
    client: AsyncClient, sample_admin_user, sample_user, db_session
):
    _login_as(client, sample_admin_user)
    token = await _token(client, f"/people/{sample_user.id}")
    r = await client.post(
        f"/people/{sample_user.id}",
        data={
            "csrf": token,
            "email": sample_user.email,
            "full_name": "",
            "password": GOOD_PW,
        },  # both boxes unticked: member, disabled
        follow_redirects=True,
    )
    assert "Their new password is set" in r.text
    await db_session.refresh(sample_user)
    assert verify_password(GOOD_PW, sample_user.hashed_password)
    assert sample_user.is_active is False


@pytest.mark.asyncio
async def test_admin_cannot_manage_self_or_superusers_or_other_tenants(
    client: AsyncClient, sample_admin_user, sample_tenant, db_session
):
    _login_as(client, sample_admin_user)
    me = sample_admin_user.id
    assert (await client.get(f"/people/{me}")).status_code == 404
    token = await _token(client, "/people")
    r = await client.post(f"/people/{me}/delete", data={"csrf": token})
    assert r.status_code == 404
    r = await client.post(
        f"/people/{me}", data={"csrf": token, "email": "a@example.com"}
    )
    assert r.status_code == 404
    await db_session.refresh(sample_admin_user)
    assert sample_admin_user.is_tenant_admin and sample_admin_user.is_active

    root = User(
        tenant_id=sample_tenant.id,
        email="root@example.com",
        hashed_password="x",
        is_superuser=True,
    )
    other = Tenant(slug="other2", name="Other", storage_quota_gb=1, max_stations=1)
    db_session.add_all([root, other])
    await db_session.flush()
    theirs = User(
        tenant_id=other.id, email="elsewhere@example.org", hashed_password="x"
    )
    db_session.add(theirs)
    await db_session.flush()
    assert (await client.get(f"/people/{root.id}")).status_code == 403
    assert (await client.get(f"/people/{theirs.id}")).status_code == 404
    page = await client.get("/people")
    assert "elsewhere@example.org" not in page.text
    assert "Server administrator" in page.text


# -- your account --------------------------------------------------------------


@pytest.mark.asyncio
async def test_account_name_and_password(client: AsyncClient, sample_user, db_session):
    _login_as(client, sample_user)
    page = await client.get("/account")
    assert page.status_code == 200
    _assert_accessible(page.text, "account")
    token = _csrf(page.text)

    r = await client.post(
        "/account/name", data={"csrf": token, "full_name": "Pat"}, follow_redirects=True
    )
    assert "Your name is saved." in r.text
    await db_session.refresh(sample_user)
    assert sample_user.full_name == "Pat"

    r = await client.post(
        "/account/password",
        data={"csrf": token, "current_password": "wrong", "new_password": GOOD_PW},
    )
    assert r.status_code == 400 and "isn&#39;t your current password" in r.text
    _assert_accessible(r.text, "account password error")

    r = await client.post(
        "/account/password",
        data={
            "csrf": token,
            "current_password": "testpassword123",
            "new_password": "weak",
        },
    )
    assert r.status_code == 400 and 'href="#new_password"' in r.text

    old_cookie = client.cookies.get(COOKIE)
    r = await client.post(
        "/account/password",
        data={
            "csrf": token,
            "current_password": "testpassword123",
            "new_password": GOOD_PW,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    # This browser stays signed in with a fresh session...
    after = await client.get("/account")
    assert after.status_code == 200 and "Your password is changed." in after.text
    # ...and the old session (any other device) no longer works.
    client.cookies.clear()
    client.cookies.set(COOKIE, old_cookie)
    assert (await client.get("/account", follow_redirects=False)).status_code == 303
    await db_session.refresh(sample_user)
    assert verify_password(GOOD_PW, sample_user.hashed_password)


# -- delete a station ----------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_station_from_web(
    client: AsyncClient,
    sample_admin_user,
    sample_tenant,
    sample_station,
    fake_systemd,
    db_session,
):
    from pathlib import Path

    from app.config import settings

    stations = Path(settings.media_base_path) / sample_tenant.slug / "stations"
    music = stations / sample_station.short_name / "music"
    music.mkdir(parents=True)
    (music / "a.mp3").write_bytes(b"x")

    _login_as(client, sample_admin_user)
    edit = await client.get(f"/stations/{sample_station.id}/edit")
    assert f'href="/stations/{sample_station.id}/delete"' in edit.text
    confirm = await client.get(f"/stations/{sample_station.id}/delete")
    assert confirm.status_code == 200 and "Delete Test Station?" in confirm.text
    assert ".deleted" in confirm.text
    _assert_accessible(confirm.text, "confirm delete station")

    r = await client.post(
        f"/stations/{sample_station.id}/delete",
        data={"csrf": _csrf(confirm.text)},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "Deleted Test Station." in (await client.get("/")).text
    db_session.expire_all()
    assert await db_session.get(Station, sample_station.id) is None
    assert [c for c in fake_systemd.calls if c[1] == "stop"]
    assert not music.exists()
    assert list((stations / ".deleted").glob("test-station-*"))


@pytest.mark.asyncio
async def test_member_cannot_delete_station(
    client: AsyncClient, sample_user, sample_station
):
    _login_as(client, sample_user)
    url = f"/stations/{sample_station.id}/delete"
    assert (await client.get(url)).status_code == 403
    token = await _token(client, "/account")
    assert (await client.post(url, data={"csrf": token})).status_code == 403
