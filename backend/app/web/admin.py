"""
Web UI management pages: add/edit stations, manage people, your own account.

Same rules as the rest of the web UI: plain forms, POST/redirect/GET, CSRF on
every change, and the same services as the JSON API. A form with problems is
re-rendered (status 400) with an error summary that is focused on load and
links to each field, and every bad field carries its own message.

Guard rails the JSON API doesn't have:
- a station's short name is fixed after creation (its music folder is named
  after it, so renaming it would orphan the library);
- admins can't demote, disable or delete themselves (no locking the tenant
  out of its last admin by accident), and tenant admins can't touch
  server administrators (superusers).
"""

from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.db.session import get_db
from app.schemas.station import StationCreate, StationUpdate
from app.schemas.user import UserCreate, UserUpdate
from app.services.station_service import StationService
from app.services.stream_service import (
    StationFilesError,
    StreamError,
    StreamService,
    get_stream_service,
)
from app.services.user_service import UserService
from app.web.routes import _is_admin, _redirect, _render, _station_for
from app.web.session import check_csrf, issue_session, require_user

router = APIRouter(include_in_schema=False)

PASSWORD_RULES = (
    "At least 12 characters, with an uppercase letter, a lowercase letter, "
    "a digit and a symbol."
)

# Plain-language messages for the validation errors people actually hit.
FIELD_MESSAGES = {
    ("name", "missing"): "Enter a station name.",
    ("name", "string_too_short"): "Enter a station name.",
    ("name", "string_too_long"): "Station names can be at most 255 characters.",
    ("short_name", "missing"): "Enter a short name.",
    ("short_name", "string_too_short"): "Enter a short name.",
    ("short_name", "string_too_long"): "Short names can be at most 50 characters.",
    ("short_name", "string_pattern_mismatch"): (
        "Use only lowercase letters, digits, - and _ in the short name."
    ),
    ("icecast_mount_point", "string_too_long"): (
        "The stream address can be at most 100 characters."
    ),
    ("email", "missing"): "Enter an email address.",
    ("email", "value_error"): "Enter a valid email address, like name@example.com.",
    ("full_name", "string_too_long"): "Names can be at most 255 characters.",
    ("password", "missing"): "Enter a password.",
    ("password", "string_too_short"): "The password must be at least 12 characters.",
    ("password", "string_too_long"): "The password can be at most 100 characters.",
}

# Form field name for a schema field, where they differ.
FORM_NAMES = {"icecast_mount_point": "mount"}


def _errors(e: ValidationError) -> dict[str, str]:
    out: dict[str, str] = {}
    for err in e.errors():
        field = str(err["loc"][0]) if err.get("loc") else "form"
        msg = FIELD_MESSAGES.get((field, err["type"]))
        if msg is None:
            msg = str(err.get("msg", "Check this value.")).removeprefix("Value error, ")
            if not msg.endswith("."):
                msg += "."
        out.setdefault(FORM_NAMES.get(field, field), msg)
    return out


def _require_admin(user: User) -> None:
    if not _is_admin(user):
        raise HTTPException(status_code=403)


def _blank(value: str) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def _service_error_field(message: str, fields: dict[str, str]) -> str:
    """Which form field a service ValueError is about (by its wording)."""
    lowered = message.lower()
    for needle, field in fields.items():
        if needle in lowered:
            return field
    return next(iter(fields.values()))


# -- stations ------------------------------------------------------------------


@router.get("/stations/new", response_class=HTMLResponse)
async def new_station_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(user)
    tenant = await db.get(Tenant, user.tenant_id)
    return _render(
        request,
        "station_form.html",
        user,
        station=None,
        tenant=tenant,
        form={},
        errors={},
    )


@router.post("/stations/new")
async def create_station(
    request: Request,
    csrf: str = Form(""),
    name: str = Form(""),
    short_name: str = Form(""),
    description: str = Form(""),
    mount: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    _require_admin(user)
    tenant = await db.get(Tenant, user.tenant_id)
    form = {
        "name": name,
        "short_name": short_name,
        "description": description,
        "mount": mount,
    }

    def again(errors):
        return _render(
            request,
            "station_form.html",
            user,
            status_code=400,
            station=None,
            tenant=tenant,
            form=form,
            errors=errors,
        )

    try:
        data = StationCreate(
            name=name.strip(),
            short_name=short_name.strip(),
            description=_blank(description),
            icecast_mount_point=_blank(mount),
        )
    except ValidationError as e:
        return again(_errors(e))
    try:
        station = await StationService(db).create_station(
            name=data.name,
            short_name=data.short_name,
            description=data.description,
            icecast_mount_point=data.icecast_mount_point,
            tenant_id=tenant.id,
        )
    except ValueError as e:
        msg = str(e)
        if "maximum station limit" in msg:
            return again(
                {
                    "name": f"Your network already has its maximum of "
                    f"{tenant.max_stations} station"
                    f"{'' if tenant.max_stations == 1 else 's'}. "
                    "Ask the server administrator to raise the limit."
                }
            )
        field = _service_error_field(
            msg, {"short_name": "short_name", "mount": "mount"}
        )
        if field == "short_name":
            msg = f"You already have a station with the short name {data.short_name}."
        return again({field: msg if msg.endswith(".") else msg + "."})
    except StationFilesError as e:
        return again(
            {"short_name": f"{e}. Try again, or ask the server administrator."}
        )
    return _redirect(
        f"/stations/{station.id}",
        "ok",
        f"Added {station.name}. Add some tracks, then start the stream.",
    )


@router.get("/stations/{station_id}/edit", response_class=HTMLResponse)
async def edit_station_page(
    station_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(user)
    tenant, station = await _station_for(db, station_id, user)
    form = {
        "name": station.name,
        "description": station.description or "",
        "mount": station.icecast_mount_point,
        "is_active": station.is_active,
    }
    return _render(
        request,
        "station_form.html",
        user,
        station=station,
        tenant=tenant,
        form=form,
        errors={},
    )


@router.post("/stations/{station_id}/edit")
async def edit_station(
    station_id: int,
    request: Request,
    csrf: str = Form(""),
    name: str = Form(""),
    description: str = Form(""),
    mount: str = Form(""),
    is_active: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    check_csrf(request, csrf)
    _require_admin(user)
    tenant, station = await _station_for(db, station_id, user)
    active = is_active is not None
    form = {
        "name": name,
        "description": description,
        "mount": mount,
        "is_active": active,
    }

    def again(errors):
        return _render(
            request,
            "station_form.html",
            user,
            status_code=400,
            station=station,
            tenant=tenant,
            form=form,
            errors=errors,
        )

    try:
        data = StationUpdate(
            name=name.strip(),
            description=description.strip(),
            icecast_mount_point=mount.strip() or None,
            is_active=active,
        )
    except ValidationError as e:
        return again(_errors(e))
    if data.icecast_mount_point is None:
        return again({"mount": "Enter a stream address."})

    on_air_fields = (
        station.name,
        station.description or "",
        station.icecast_mount_point,
    )
    # Only validate the mount when it changes: a station created before mounts
    # were namespaced per tenant must still be editable.
    new_mount = (
        data.icecast_mount_point
        if data.icecast_mount_point != station.icecast_mount_point
        else None
    )
    try:
        state = streams.state(station)
    except StreamError:
        state = "unknown"
    try:
        await StationService(db).update_station(
            station_id=station.id,
            name=data.name,
            description=data.description,
            icecast_mount_point=new_mount,
            is_active=data.is_active,
        )
    except ValueError as e:
        msg = str(e)
        return again({"mount": msg if msg.endswith(".") else msg + "."})

    back = f"/stations/{station.id}"
    saved = f"Saved {station.name}."
    running = state in ("active", "activating")
    try:
        if not station.is_active and running:
            streams.control(tenant, station, "stop")
            station.stream_enabled = False
            await db.commit()
            return _redirect(
                back,
                "ok",
                f"{saved} The station is inactive, so its stream is stopped.",
            )
        if not station.is_active:
            station.stream_enabled = False
            await db.commit()
        elif running and on_air_fields != (
            station.name,
            station.description or "",
            station.icecast_mount_point,
        ):
            streams.control(tenant, station, "restart")
            return _redirect(
                back, "ok", f"{saved} The stream is restarting with the new settings."
            )
    except StreamError as e:
        return _redirect(
            back,
            "error",
            f"{saved} But the stream couldn't be updated: {e}. Restart it to apply the changes.",
        )
    return _redirect(back, "ok", saved)


@router.get("/stations/{station_id}/delete", response_class=HTMLResponse)
async def confirm_delete_station(
    station_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(user)
    _, station = await _station_for(db, station_id, user)
    return _render(request, "confirm_station_delete.html", user, station=station)


@router.post("/stations/{station_id}/delete")
async def delete_station(
    station_id: int,
    request: Request,
    csrf: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    check_csrf(request, csrf)
    _require_admin(user)
    _, station = await _station_for(db, station_id, user)
    name = station.name
    back = f"/stations/{station.id}"
    # Same order as the API: stop the stream (refuse if it can't be stopped,
    # or Liquidsoap would keep streaming with no station behind it), then
    # move the files aside, then remove the station.
    try:
        streams.teardown(station)
    except StreamError as e:
        return _redirect(back, "error", f"{name} was not deleted: {e}")
    try:
        await StationService(db).delete_station(station.id)
    except StationFilesError as e:
        return _redirect(back, "error", f"{name} was not deleted: {e}")
    return _redirect("/", "ok", f"Deleted {name}.")


# -- people --------------------------------------------------------------------


async def _person_for(db: AsyncSession, user_id: int, user: User) -> User:
    """Another user in the admin's tenant that this admin may manage."""
    _require_admin(user)
    person = await UserService(db).get_user(user_id)
    if person is None or person.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404)  # don't reveal other tenants' users
    if person.id == user.id:
        raise HTTPException(status_code=404)  # your own account is /account
    if person.is_superuser and not user.is_superuser:
        raise HTTPException(status_code=403)
    return person


@router.get("/people", response_class=HTMLResponse)
async def people_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(user)
    tenant = await db.get(Tenant, user.tenant_id)
    people = (
        await db.scalars(
            select(User)
            .where(User.tenant_id == user.tenant_id)
            .order_by(User.full_name.is_(None), User.full_name, User.email)
        )
    ).all()
    return _render(request, "users.html", user, tenant=tenant, people=people)


@router.get("/people/new", response_class=HTMLResponse)
async def new_person_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(user)
    tenant = await db.get(Tenant, user.tenant_id)
    return _render(
        request,
        "user_form.html",
        user,
        person=None,
        tenant=tenant,
        form={},
        errors={},
        password_rules=PASSWORD_RULES,
    )


@router.post("/people/new")
async def create_person(
    request: Request,
    csrf: str = Form(""),
    email: str = Form(""),
    full_name: str = Form(""),
    password: str = Form(""),
    is_tenant_admin: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    _require_admin(user)
    tenant = await db.get(Tenant, user.tenant_id)
    form = {
        "email": email,
        "full_name": full_name,
        "is_tenant_admin": is_tenant_admin is not None,
    }

    def again(errors):
        return _render(
            request,
            "user_form.html",
            user,
            status_code=400,
            person=None,
            tenant=tenant,
            form=form,
            errors=errors,
            password_rules=PASSWORD_RULES,
        )

    try:
        data = UserCreate(
            email=email.strip(),
            full_name=_blank(full_name),
            password=password,
            is_tenant_admin=form["is_tenant_admin"],
        )
    except ValidationError as e:
        return again(_errors(e))
    try:
        person = await UserService(db).create_user(
            email=data.email,
            password=data.password,
            full_name=data.full_name,
            is_tenant_admin=data.is_tenant_admin,
            tenant_id=tenant.id,
        )
    except ValueError:
        return again(
            {
                "email": f"Someone with the email {data.email} already has an account here."
            }
        )
    return _redirect(
        "/people",
        "ok",
        f"Added {person.full_name or person.email}. They can sign in now.",
    )


@router.get("/people/{user_id}", response_class=HTMLResponse)
async def edit_person_page(
    user_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    person = await _person_for(db, user_id, user)
    tenant = await db.get(Tenant, user.tenant_id)
    form = {
        "email": person.email,
        "full_name": person.full_name or "",
        "is_tenant_admin": person.is_tenant_admin,
        "is_active": person.is_active,
    }
    return _render(
        request,
        "user_form.html",
        user,
        person=person,
        tenant=tenant,
        form=form,
        errors={},
        password_rules=PASSWORD_RULES,
    )


@router.post("/people/{user_id}")
async def edit_person(
    user_id: int,
    request: Request,
    csrf: str = Form(""),
    email: str = Form(""),
    full_name: str = Form(""),
    password: str = Form(""),
    is_tenant_admin: Optional[str] = Form(None),
    is_active: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    person = await _person_for(db, user_id, user)
    tenant = await db.get(Tenant, user.tenant_id)
    form = {
        "email": email,
        "full_name": full_name,
        "is_tenant_admin": is_tenant_admin is not None,
        "is_active": is_active is not None,
    }

    def again(errors):
        return _render(
            request,
            "user_form.html",
            user,
            status_code=400,
            person=person,
            tenant=tenant,
            form=form,
            errors=errors,
            password_rules=PASSWORD_RULES,
        )

    if not email.strip():
        return again({"email": "Enter an email address."})
    try:
        data = UserUpdate(
            email=email.strip(),
            full_name=full_name.strip(),
            password=password or None,
            is_tenant_admin=form["is_tenant_admin"],
            is_active=form["is_active"],
        )
    except ValidationError as e:
        return again(_errors(e))
    try:
        await UserService(db).update_user(
            user_id=person.id,
            email=data.email,
            full_name=data.full_name,
            password=data.password,
            is_tenant_admin=data.is_tenant_admin,
            is_active=data.is_active,
        )
    except ValueError:
        return again({"email": f"Someone else already uses the email {data.email}."})
    name = person.full_name or person.email
    extra = ""
    if data.password:
        extra = " Their new password is set and they were signed out everywhere."
    elif not data.is_active:
        extra = " They can't sign in until you allow it again."
    return _redirect("/people", "ok", f"Saved {name}.{extra}")


@router.get("/people/{user_id}/delete", response_class=HTMLResponse)
async def confirm_delete_person(
    user_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    person = await _person_for(db, user_id, user)
    return _render(request, "confirm_user_delete.html", user, person=person)


@router.post("/people/{user_id}/delete")
async def delete_person(
    user_id: int,
    request: Request,
    csrf: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    person = await _person_for(db, user_id, user)
    name = person.full_name or person.email
    await UserService(db).delete_user(person.id)
    return _redirect("/people", "ok", f"Deleted {name}.")


# -- your account --------------------------------------------------------------


async def _account(
    request, user, db, status_code=200, form=None, name_errors=None, pw_errors=None
):
    tenant = await db.get(Tenant, user.tenant_id)
    return _render(
        request,
        "account.html",
        user,
        status_code=status_code,
        tenant=tenant,
        form=form or {"full_name": user.full_name or ""},
        name_errors=name_errors or {},
        pw_errors=pw_errors or {},
        password_rules=PASSWORD_RULES,
    )


@router.get("/account", response_class=HTMLResponse)
async def account_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    return await _account(request, user, db)


@router.post("/account/name")
async def account_name(
    request: Request,
    csrf: str = Form(""),
    full_name: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    try:
        data = UserUpdate(full_name=full_name.strip())
    except ValidationError as e:
        return await _account(
            request,
            user,
            db,
            400,
            form={"full_name": full_name},
            name_errors=_errors(e),
        )
    await UserService(db).update_user(user_id=user.id, full_name=data.full_name)
    return _redirect("/account", "ok", "Your name is saved.")


@router.post("/account/password")
async def account_password(
    request: Request,
    csrf: str = Form(""),
    current_password: str = Form(""),
    new_password: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    if not current_password or not verify_password(
        current_password, user.hashed_password
    ):
        return await _account(
            request,
            user,
            db,
            400,
            pw_errors={"current_password": "That isn't your current password."},
        )
    if not new_password:
        return await _account(
            request, user, db, 400, pw_errors={"new_password": "Enter a new password."}
        )
    try:
        data = UserUpdate(password=new_password)
    except ValidationError as e:
        errs = _errors(e)
        return await _account(
            request,
            user,
            db,
            400,
            pw_errors={
                "new_password": errs.get("password", "Choose a different password.")
            },
        )
    # update_user revokes every session of this user; re-issue this one so
    # changing your password doesn't sign you out of the page you're on.
    await UserService(db).update_user(user_id=user.id, password=data.password)
    resp = _redirect(
        "/account",
        "ok",
        "Your password is changed. Other devices have been signed out.",
    )
    issue_session(resp, request, user)
    return resp
