"""disruptor-cli, run as a real subprocess against the test database."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import AsyncClient

BACKEND = Path(__file__).resolve().parents[1]
GOOD_PW = "Str0ng!CliPass-1"


@pytest.fixture
def cli(tmp_path, test_engine):
    """Run disruptor-cli; tables exist (test_engine) and zfs is a recording fake."""
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    log = tmp_path / "zfs.log"
    state = tmp_path / "zfs-state"
    state.mkdir()
    zfs = fakebin / "zfs"
    # Stateful fake (as root: create also mounts). Datasets are files in
    # $STATE named after the dataset with '/' -> '%'; properties are lines.
    zfs.write_text(
        f"""#!/bin/sh
echo "zfs $*" >> {log}
STATE={state}
eval last=\\${{$#}}
f="$STATE/$(echo "$last" | tr / %)"
case "$1" in
  create) [ -e "$f" ] && {{ echo "cannot create '$last': dataset already exists" >&2; exit 1; }}
          echo "mounted=yes" > "$f"
          for a in "$@"; do case "$a" in *=*) echo "$a" >> "$f";; esac; done ;;
  list)   [ -e "$f" ] || {{ echo "cannot open '$last': dataset does not exist" >&2; exit 1; }}
          echo "$last" ;;
  get)    prop=$(eval echo \\${{$(($#-1))}})
          v=$(grep "^$prop=" "$f" 2>/dev/null | tail -1 | cut -d= -f2-); echo "${{v:--}}" ;;
  set)    echo "$2" >> "$f" ;;
esac
exit 0
"""
    )
    zfs.chmod(0o755)

    systemctl_log = tmp_path / "systemctl.log"
    systemctl = fakebin / "systemctl"
    systemctl.write_text(
        f'#!/bin/sh\necho "$*" >> {systemctl_log}\n'
        '[ "$1" = "is-active" ] && echo active\nexit 0\n'
    )
    systemctl.chmod(0o755)

    env = {
        **os.environ,
        "PATH": f"{fakebin}:{os.environ['PATH']}",
        "PYTHONPATH": str(BACKEND),
        "LIQUIDSOAP_CONFIG_DIR": str(tmp_path / "liquidsoap"),
        "MEDIA_BASE_PATH": str(tmp_path / "media"),
    }

    def run(*args, stdin=None):
        return subprocess.run(
            [sys.executable, "-m", "app.cli", *args],
            cwd=BACKEND,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )

    run.zfs_log = log
    run.systemctl_log = systemctl_log
    return run


@pytest.mark.asyncio
async def test_superuser_create_then_login_through_api(cli, client: AsyncClient):
    r = cli(
        "superuser",
        "create",
        "--email",
        "root@example.com",
        "--password-stdin",
        stdin=GOOD_PW + "\n",
    )
    assert r.returncode == 0, r.stderr
    assert "created superuser" in r.stdout

    login = await client.post(
        "/api/v1/auth/login",
        json={"tenant": "system", "email": "root@example.com", "password": GOOD_PW},
    )
    assert login.status_code == 200, login.text
    me = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert me.json()["is_superuser"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "password, msg",
    [
        ("short1!A", "12"),
        ("alllowercase123!", "uppercase"),
        ("NoDigitsHere!!x", "digit"),
    ],
)
async def test_weak_password_is_rejected(cli, password, msg):
    r = cli(
        "superuser",
        "create",
        "--email",
        "w@example.com",
        "--password-stdin",
        stdin=password + "\n",
    )
    assert r.returncode == 1
    assert msg in r.stderr


@pytest.mark.asyncio
async def test_password_stdin_empty_is_rejected(cli):
    r = cli(
        "superuser", "create", "--email", "e@example.com", "--password-stdin", stdin=""
    )
    assert r.returncode == 1
    assert "no password" in r.stderr


@pytest.mark.asyncio
async def test_password_is_never_an_argument(cli):
    r = cli("superuser", "create", "--help")
    assert "--password-stdin" in r.stdout
    assert "--password " not in r.stdout and "--password=" not in r.stdout


@pytest.mark.asyncio
async def test_duplicate_superuser_is_rejected(cli):
    args = ("superuser", "create", "--email", "d@example.com", "--password-stdin")
    assert cli(*args, stdin=GOOD_PW + "\n").returncode == 0
    r = cli(*args, stdin=GOOD_PW + "\n")
    assert r.returncode == 1 and "already exists" in r.stderr


@pytest.mark.asyncio
async def test_tenant_create_add_admin_list(cli, client: AsyncClient):
    r = cli(
        "tenant", "create", "--slug", "kxyz", "--name", "KXYZ Radio", "--quota-gb", "20"
    )
    assert r.returncode == 0, r.stderr
    assert "created tenant kxyz" in r.stdout
    zfs = cli.zfs_log.read_text()
    assert "zfs create" in zfs and "quota=20G" in zfs and "tenants/kxyz" in zfs

    r = cli(
        "tenant",
        "add-admin",
        "--tenant",
        "kxyz",
        "--email",
        "boss@example.com",
        "--password-stdin",
        stdin=GOOD_PW + "\n",
    )
    assert r.returncode == 0, r.stderr

    login = await client.post(
        "/api/v1/auth/login",
        json={"tenant": "kxyz", "email": "boss@example.com", "password": GOOD_PW},
    )
    assert login.status_code == 200, login.text

    listing = cli("tenant", "list")
    assert listing.returncode == 0
    assert "kxyz" in listing.stdout and "KXYZ Radio" in listing.stdout


@pytest.mark.asyncio
async def test_stream_resume_starts_only_streams_meant_to_run(cli, test_engine):
    from sqlalchemy import text

    # Committed rows (the CLI subprocess has its own connection).
    async with test_engine.begin() as conn:
        tid = (
            await conn.execute(
                text(
                    "INSERT INTO tenants (slug, name, storage_quota_gb, max_stations, is_active) "
                    "VALUES ('res', 'Res', 1, 5, true) RETURNING id"
                )
            )
        ).scalar_one()
        for i, (short, enabled, active) in enumerate(
            [("on", True, True), ("off", False, True), ("disabled", True, False)]
        ):
            await conn.execute(
                text(
                    "INSERT INTO stations (tenant_id, name, short_name, liquidsoap_port, "
                    "harbor_port, icecast_mount_point, harbor_password, stream_enabled, is_active) "
                    "VALUES (:t, :n, :n, :lp, :hp, :m, 'pw', :e, :a)"
                ),
                {
                    "t": tid,
                    "n": short,
                    "lp": 61000 + i,
                    "hp": 62000 + i,
                    "m": f"/res/{short}",
                    "e": enabled,
                    "a": active,
                },
            )

    r = cli("stream", "resume")
    assert r.returncode == 0, r.stderr + r.stdout
    started = [
        line
        for line in cli.systemctl_log.read_text().splitlines()
        if line.startswith("restart ")
    ]
    assert len(started) == 1, (
        started
    )  # only 'on': 'off' not enabled, 'disabled' inactive
    assert "res/on" in r.stdout


@pytest.mark.asyncio
async def test_stream_resume_with_nothing_to_do(cli):
    r = cli("stream", "resume")
    assert r.returncode == 0
    assert "no streams to resume" in r.stdout


@pytest.mark.asyncio
async def test_tenant_errors(cli):
    assert (
        "reserved" in cli("tenant", "create", "--slug", "system", "--name", "X").stderr
    )
    assert cli("tenant", "create", "--slug", "Bad Slug!", "--name", "X").returncode == 1

    assert cli("tenant", "create", "--slug", "dup", "--name", "Dup").returncode == 0
    r = cli("tenant", "create", "--slug", "dup", "--name", "Dup again")
    assert r.returncode == 1 and "already exists" in r.stderr

    r = cli(
        "tenant",
        "add-admin",
        "--tenant",
        "nope",
        "--email",
        "x@example.com",
        "--password-stdin",
        stdin=GOOD_PW + "\n",
    )
    assert r.returncode == 1 and "no tenant" in r.stderr
