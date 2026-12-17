"""Station media library: upload, list, delete (files land in the music dir)."""

import errno
import io
import os
import stat
import struct
import wave
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.config import settings

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def _wav_bytes(seconds: float = 0.5, rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", (i * 97) % 3000) for i in range(int(rate * seconds))
            )
        )
    return buf.getvalue()


def _music_dir(tenant, station) -> Path:
    return (
        Path(settings.media_base_path)
        / tenant.slug
        / "stations"
        / station.short_name
        / "music"
    )


async def _upload(
    client, headers, station_id, name, data, ctype="application/octet-stream"
):
    return await client.post(
        f"/api/v1/stations/{station_id}/tracks",
        headers=headers,
        files={"file": (name, data, ctype)},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture, fmt, title",
    [
        ("tone.mp3", "mp3", "Fixture Tone"),
        ("tone.flac", "flac", "Fixture FLAC"),
        ("tone.ogg", "ogg", "Fixture Ogg"),
    ],
)
async def test_upload_reads_audio_and_tags_and_stores_by_hash(
    client: AsyncClient,
    admin_auth_headers,
    sample_station,
    sample_tenant,
    fixture,
    fmt,
    title,
):
    data = (FIX / fixture).read_bytes()
    r = await _upload(client, admin_auth_headers, sample_station.id, fixture, data)
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["format"] == fmt
    assert t["title"] == title
    assert t["artist"] == "Disruptor Tests"
    assert 0.9 < t["duration_seconds"] < 1.2
    assert t["size_bytes"] == len(data)
    assert t["original_filename"] == fixture
    assert "stored_filename" not in t  # storage layout isn't exposed

    music = _music_dir(sample_tenant, sample_station)
    files = list(music.iterdir())
    assert len(files) == 1
    stored = files[0]
    assert stored.name == f"{t['sha256'][:24]}.{fmt}"
    assert stored.read_bytes() == data
    assert stat.S_IMODE(os.stat(stored).st_mode) == 0o640
    assert not any((music.parent / ".incoming").iterdir())  # no partial files left


@pytest.mark.asyncio
async def test_mp3_album_and_genre_tags(
    client: AsyncClient, admin_auth_headers, sample_station
):
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "a.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    assert r.json()["album"] == "Fixtures"
    assert r.json()["genre"] == "Test"


@pytest.mark.asyncio
async def test_untagged_wav_is_accepted_with_empty_tags(
    client: AsyncClient, admin_auth_headers, sample_station
):
    r = await _upload(
        client, admin_auth_headers, sample_station.id, "raw.wav", _wav_bytes()
    )
    assert r.status_code == 201, r.text
    assert r.json()["format"] == "wav"
    assert r.json()["title"] is None
    assert r.json()["sample_rate"] == 8000


@pytest.mark.asyncio
async def test_format_comes_from_content_not_name(
    client: AsyncClient, admin_auth_headers, sample_station
):
    # A FLAC file named .mp3 with an mp3 content-type is still FLAC.
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "lies.mp3",
        (FIX / "tone.flac").read_bytes(),
        "audio/mpeg",
    )
    assert r.status_code == 201, r.text
    assert r.json()["format"] == "flac"


@pytest.mark.asyncio
async def test_duplicate_upload_is_409_with_existing_id(
    client: AsyncClient, admin_auth_headers, sample_station
):
    data = (FIX / "tone.mp3").read_bytes()
    first = await _upload(
        client, admin_auth_headers, sample_station.id, "one.mp3", data
    )
    dup = await _upload(client, admin_auth_headers, sample_station.id, "two.mp3", data)
    assert dup.status_code == 409
    assert dup.json()["detail"]["track_id"] == first.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, data",
    [
        ("notes.mp3", b"definitely not audio\n" * 50),
        ("empty.mp3", b""),
        ("script.ogg", b"#!/bin/sh\nrm -rf /\n"),
    ],
)
async def test_non_audio_is_415_and_nothing_is_stored(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant, name, data
):
    r = await _upload(client, admin_auth_headers, sample_station.id, name, data)
    assert r.status_code == 415, r.text
    music = _music_dir(sample_tenant, sample_station)
    assert not music.exists() or not any(music.iterdir())
    incoming = music.parent / ".incoming"
    assert not incoming.exists() or not any(incoming.iterdir())


@pytest.mark.asyncio
async def test_disallowed_format_is_415(
    client: AsyncClient, admin_auth_headers, sample_station, monkeypatch
):
    monkeypatch.setattr(settings, "media_allowed_formats", "mp3")
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "x.flac",
        (FIX / "tone.flac").read_bytes(),
    )
    assert r.status_code == 415
    assert "not allowed" in r.json()["detail"]


@pytest.mark.asyncio
async def test_oversize_upload_is_413(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant, monkeypatch
):
    monkeypatch.setattr(settings, "media_max_upload_size_mb", 0)
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "big.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    assert r.status_code == 413
    assert not any(
        (_music_dir(sample_tenant, sample_station).parent / ".incoming").iterdir()
    )


@pytest.mark.asyncio
async def test_quota_exceeded_is_507_and_cleans_up(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant, monkeypatch
):
    from app.services import media_service

    def full(*a, **k):
        raise OSError(errno.EDQUOT, "Disk quota exceeded")

    monkeypatch.setattr(media_service.os, "replace", full)
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "q.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    assert r.status_code == 507
    music = _music_dir(sample_tenant, sample_station)
    assert not any(music.iterdir())
    assert not any((music.parent / ".incoming").iterdir())
    listing = await client.get(
        f"/api/v1/stations/{sample_station.id}/tracks", headers=admin_auth_headers
    )
    assert listing.json()["total"] == 0


@pytest.mark.asyncio
async def test_path_traversal_filename_is_only_metadata(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant
):
    r = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "../../../etc/cron.d/evil.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["original_filename"] == "evil.mp3"
    stored = list(_music_dir(sample_tenant, sample_station).iterdir())
    assert len(stored) == 1 and "evil" not in stored[0].name


@pytest.mark.asyncio
async def test_list_search_and_paging(
    client: AsyncClient, admin_auth_headers, sample_station
):
    for name in ("tone.mp3", "tone.flac", "tone.ogg"):
        await _upload(
            client,
            admin_auth_headers,
            sample_station.id,
            name,
            (FIX / name).read_bytes(),
        )
    base = f"/api/v1/stations/{sample_station.id}/tracks"

    allr = await client.get(base, headers=admin_auth_headers)
    assert allr.json()["total"] == 3

    found = await client.get(base, params={"q": "flac"}, headers=admin_auth_headers)
    assert [t["format"] for t in found.json()["items"]] == ["flac"]

    page = await client.get(
        base, params={"limit": 2, "offset": 2}, headers=admin_auth_headers
    )
    assert page.json()["total"] == 3 and len(page.json()["items"]) == 1


@pytest.mark.asyncio
async def test_regular_user_can_list_but_not_upload_or_delete(
    client: AsyncClient, admin_auth_headers, auth_headers, sample_station
):
    up = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "a.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    base = f"/api/v1/stations/{sample_station.id}/tracks"
    assert (await client.get(base, headers=auth_headers)).status_code == 200
    assert (
        await _upload(
            client,
            auth_headers,
            sample_station.id,
            "b.ogg",
            (FIX / "tone.ogg").read_bytes(),
        )
    ).status_code == 403
    assert (
        await client.delete(f"{base}/{up.json()['id']}", headers=auth_headers)
    ).status_code == 403


@pytest.mark.asyncio
async def test_other_tenants_station_is_forbidden(
    client: AsyncClient, admin_auth_headers, db_session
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
        liquidsoap_port=52001,
        harbor_port=52002,
        icecast_mount_point="/other/theirs",
    )
    db_session.add(st)
    await db_session.flush()

    assert (
        await client.get(f"/api/v1/stations/{st.id}/tracks", headers=admin_auth_headers)
    ).status_code == 403
    r = await _upload(
        client, admin_auth_headers, st.id, "a.mp3", (FIX / "tone.mp3").read_bytes()
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_delete_removes_row_and_file(
    client: AsyncClient, admin_auth_headers, sample_station, sample_tenant
):
    up = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "a.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    url = f"/api/v1/stations/{sample_station.id}/tracks/{up.json()['id']}"
    assert (await client.delete(url, headers=admin_auth_headers)).status_code == 204
    assert not any(_music_dir(sample_tenant, sample_station).iterdir())
    assert (await client.get(url, headers=admin_auth_headers)).status_code == 404


@pytest.mark.asyncio
async def test_track_id_must_belong_to_station(
    client: AsyncClient, admin_auth_headers, sample_station, db_session
):
    from app.db.models.station import Station

    second = Station(
        tenant_id=sample_station.tenant_id,
        name="Second",
        short_name="second",
        liquidsoap_port=53001,
        harbor_port=53002,
        icecast_mount_point="/test-tenant/second",
    )
    db_session.add(second)
    await db_session.flush()
    up = await _upload(
        client,
        admin_auth_headers,
        sample_station.id,
        "a.mp3",
        (FIX / "tone.mp3").read_bytes(),
    )
    r = await client.get(
        f"/api/v1/stations/{second.id}/tracks/{up.json()['id']}",
        headers=admin_auth_headers,
    )
    assert r.status_code == 404
