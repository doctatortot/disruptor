"""
disruptor-cli: operator commands for a Disruptor server.

    disruptor-cli superuser create --email admin@example.com
    disruptor-cli tenant create --slug my-radio --name "My Radio"
    disruptor-cli tenant add-admin --tenant my-radio --email dj@example.com
    disruptor-cli tenant list
    disruptor-cli status

Passwords are read from a hidden prompt (with confirmation) or, for scripts,
from stdin with --password-stdin. They are never accepted as arguments,
because arguments are visible to every user in `ps`.
"""

import asyncio
import sys
from typing import Optional

import click
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from app.core.security import get_password_hash
from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.db.session import AsyncSessionLocal
from app.schemas.tenant import TenantCreate
from app.schemas.user import UserCreate
from app.services.tenant_service import TenantService
from app.services.user_service import UserService

SYSTEM_TENANT = "system"

out = Console()
err = Console(stderr=True)


def fail(msg: str) -> None:
    err.print(f"[red]error:[/red] {msg}")
    sys.exit(1)


def _validation_message(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())


def read_password(password_stdin: bool) -> str:
    if password_stdin:
        pw = sys.stdin.readline().rstrip("\n")
        if not pw:
            fail("--password-stdin given but no password on stdin")
        return pw
    return click.prompt("Password", hide_input=True, confirmation_prompt=True)


def validated_user(email: str, password: str, full_name: Optional[str]) -> UserCreate:
    try:
        return UserCreate(email=email, password=password, full_name=full_name)
    except ValidationError as e:
        fail(_validation_message(e))


def run(coro):
    return asyncio.run(coro)


@click.group()
def cli():
    """Disruptor operator commands."""


# -- superuser ---------------------------------------------------------------


@cli.group()
def superuser():
    """System superusers (can manage every tenant)."""


@superuser.command("create")
@click.option("--email", required=True)
@click.option("--name", "full_name", default=None, help="Full name")
@click.option("--password-stdin", is_flag=True, help="Read the password from stdin")
def superuser_create(email: str, full_name: Optional[str], password_stdin: bool):
    """Create a superuser (in the internal 'system' tenant)."""
    user = validated_user(email, read_password(password_stdin), full_name)

    async def go():
        async with AsyncSessionLocal() as db:
            tenant = await db.scalar(select(Tenant).where(Tenant.slug == SYSTEM_TENANT))
            if tenant is None:
                # Holds superusers only: no stations, no media, no ZFS dataset.
                tenant = Tenant(
                    slug=SYSTEM_TENANT,
                    name="System",
                    storage_quota_gb=1,
                    max_stations=0,
                    is_active=True,
                )
                db.add(tenant)
                await db.flush()
            exists = await db.scalar(
                select(User.id).where(
                    User.tenant_id == tenant.id, User.email == user.email
                )
            )
            if exists:
                fail(f"superuser {user.email} already exists")
            db.add(
                User(
                    tenant_id=tenant.id,
                    email=user.email,
                    full_name=user.full_name,
                    hashed_password=get_password_hash(user.password),
                    is_superuser=True,
                    is_tenant_admin=True,
                    is_active=True,
                )
            )
            await db.commit()

    run(go())
    out.print(
        f"[green]created superuser[/green] {user.email} "
        f"(log in with tenant [bold]{SYSTEM_TENANT}[/bold])"
    )


# -- tenants -----------------------------------------------------------------


@cli.group()
def tenant():
    """Tenants (radio networks) and their admins."""


@tenant.command("create")
@click.option("--slug", required=True, help="URL-safe id, e.g. my-radio")
@click.option("--name", required=True)
@click.option("--quota-gb", type=int, default=None, help="Storage quota (ZFS)")
@click.option("--max-stations", type=int, default=5, show_default=True)
def tenant_create(slug: str, name: str, quota_gb: Optional[int], max_stations: int):
    """Create a tenant (and its ZFS dataset)."""
    if slug == SYSTEM_TENANT:
        fail(f"'{SYSTEM_TENANT}' is reserved")
    try:
        req = TenantCreate(
            slug=slug, name=name, storage_quota_gb=quota_gb, max_stations=max_stations
        )
    except ValidationError as e:
        fail(_validation_message(e))

    async def go():
        async with AsyncSessionLocal() as db:
            try:
                return await TenantService(db).create_tenant(
                    slug=req.slug,
                    name=req.name,
                    storage_quota_gb=req.storage_quota_gb,
                    max_stations=req.max_stations,
                )
            except ValueError as e:
                fail(str(e))

    t = run(go())
    out.print(
        f"[green]created tenant[/green] {t.slug} (id {t.id}, quota {t.storage_quota_gb} GB)"
    )


@tenant.command("add-admin")
@click.option("--tenant", "slug", required=True, help="Tenant slug")
@click.option("--email", required=True)
@click.option("--name", "full_name", default=None, help="Full name")
@click.option("--password-stdin", is_flag=True, help="Read the password from stdin")
def tenant_add_admin(
    slug: str, email: str, full_name: Optional[str], password_stdin: bool
):
    """Create a tenant admin."""
    user = validated_user(email, read_password(password_stdin), full_name)

    async def go():
        async with AsyncSessionLocal() as db:
            t = await db.scalar(select(Tenant).where(Tenant.slug == slug))
            if t is None:
                fail(f"no tenant '{slug}'")
            try:
                await UserService(db).create_user(
                    email=user.email,
                    password=user.password,
                    full_name=user.full_name,
                    is_tenant_admin=True,
                    tenant_id=t.id,
                )
            except ValueError as e:
                fail(str(e))

    run(go())
    out.print(f"[green]created tenant admin[/green] {user.email} in {slug}")


@tenant.command("list")
def tenant_list():
    """List tenants with station and user counts."""

    async def go():
        async with AsyncSessionLocal() as db:
            stations = (
                select(Station.tenant_id, func.count().label("n"))
                .group_by(Station.tenant_id)
                .subquery()
            )
            users = (
                select(User.tenant_id, func.count().label("n"))
                .group_by(User.tenant_id)
                .subquery()
            )
            rows = await db.execute(
                select(Tenant, stations.c.n, users.c.n)
                .outerjoin(stations, stations.c.tenant_id == Tenant.id)
                .outerjoin(users, users.c.tenant_id == Tenant.id)
                .order_by(Tenant.id)
            )
            return rows.all()

    table = Table("id", "slug", "name", "stations", "users", "quota GB", "active")
    for t, n_st, n_us in run(go()):
        table.add_row(
            str(t.id),
            t.slug,
            t.name,
            str(n_st or 0),
            str(n_us or 0),
            str(t.storage_quota_gb),
            "yes" if t.is_active else "no",
        )
    out.print(table)


@tenant.command("snapshot-all")
def tenant_snapshot_all():
    """Snapshot every tenant's ZFS dataset (run daily by disruptor-snapshot.timer).

    Only creates snapshots; pruning old ones is a separate, deliberate step.
    """
    from datetime import datetime, timezone

    from app.utils.zfs import ZFSError

    name = "auto-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    async def go():
        results = []
        async with AsyncSessionLocal() as db:
            tenants = (
                await db.scalars(
                    select(Tenant)
                    .where(Tenant.slug != SYSTEM_TENANT)
                    .order_by(Tenant.id)
                )
            ).all()
            service = TenantService(db)
            for t in tenants:
                try:
                    results.append(
                        (t.slug, True, await service.create_snapshot(t.id, name))
                    )
                except (ZFSError, ValueError) as e:
                    results.append((t.slug, False, str(e)))
        return results

    results = run(go())
    for slug, ok, detail in results:
        out.print(
            f"{'[green]ok[/green]  ' if ok else '[red]FAIL[/red]'} {slug}: {detail}"
        )
    if not results:
        out.print("no tenants to snapshot")
    sys.exit(0 if all(ok for _, ok, _ in results) else 1)


# -- streams -----------------------------------------------------------------


@cli.group()
def stream():
    """Station streams."""


@stream.command("resume")
def stream_resume():
    """(Re)start every stream that should be running.

    Run at boot and at the end of every install/upgrade by
    disruptor-streams.service. A stream should be running when it was last
    started through the API (stream_enabled) and its station and tenant are
    active. Each config is rewritten from the current code and the unit is
    *restarted*: after an upgrade a running station would otherwise keep the
    old template, then crash-loop on its next restart once the config format
    changed. At boot, restart is the same as start.
    """
    from app.services.stream_service import StreamError, StreamService

    async def go():
        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                select(Station, Tenant)
                .join(Tenant, Tenant.id == Station.tenant_id)
                .where(
                    Station.stream_enabled.is_(True),
                    Station.is_active.is_(True),
                    Tenant.is_active.is_(True),
                )
                .order_by(Station.id)
            )
            return rows.all()

    streams = StreamService()
    failed = 0
    rows = run(go())
    for station, tenant in rows:
        try:
            state = streams.control(tenant, station, "restart")
            out.print(
                f"[green]ok[/green]   {station.id} {tenant.slug}/{station.short_name}: {state}"
            )
        except StreamError as e:
            failed += 1
            out.print(
                f"[red]FAIL[/red] {station.id} {tenant.slug}/{station.short_name}: {e}"
            )
    if not rows:
        out.print("no streams to resume")
    sys.exit(1 if failed else 0)


# -- status ------------------------------------------------------------------


@cli.command()
def status():
    """Check the database, Redis, Icecast and every station's stream."""
    import httpx
    import redis.asyncio as aioredis

    from app.config import settings
    from app.services.stream_service import StreamError, StreamService

    ok = True

    async def go():
        nonlocal ok
        async with AsyncSessionLocal() as db:
            try:
                await db.execute(select(1))
                out.print("database  [green]ok[/green]")
            except Exception as e:  # report, don't crash
                ok = False
                out.print(f"database  [red]FAIL[/red] {e}")
                return []
            stations = (await db.scalars(select(Station).order_by(Station.id))).all()

        try:
            r = aioredis.from_url(settings.redis_url)
            await r.ping()
            await r.aclose()
            out.print("redis     [green]ok[/green]")
        except Exception as e:
            ok = False
            out.print(f"redis     [red]FAIL[/red] {e}")

        url = f"http://{settings.icecast_host}:{settings.icecast_port}/status-json.xsl"
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                (await c.get(url)).raise_for_status()
            out.print("icecast   [green]ok[/green]")
        except Exception as e:
            ok = False
            out.print(f"icecast   [red]FAIL[/red] {e}")
        return stations

    stations = run(go())
    if stations:
        streams = StreamService()
        table = Table("station", "mount", "stream")
        for st in stations:
            try:
                state = streams.state(st)
            except StreamError as e:
                state = f"unknown ({e})"
            colour = "green" if state == "active" else "yellow"
            table.add_row(
                f"{st.id} {st.short_name}",
                st.icecast_mount_point,
                f"[{colour}]{state}[/{colour}]",
            )
        out.print(table)
    sys.exit(0 if ok else 1)


def main():
    cli()


if __name__ == "__main__":
    main()
