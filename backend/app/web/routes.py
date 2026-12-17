"""
Web UI routes (server-rendered, accessibility-first).

Every page works without JavaScript: forms are plain POSTs that redirect
back (POST/redirect/GET). htmx is only used to refresh "now playing" on
the station page. All authorization goes through the same services and
checks as the JSON API.
"""

import json
from typing import Optional
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import limiter
from app.core.security import invalidate_user_tokens
from app.db.models.station import Station
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.db.session import get_db
from app.services.auth_service import AuthService
from app.services.media_service import DuplicateTrack, MediaError, MediaService
from app.services.station_service import StationService
from app.services.stream_service import (
    HARBOR_MOUNT,
    HARBOR_USER,
    StreamError,
    StreamService,
    get_stream_service,
    listen_url,
)
from app.config import settings
from app.web.session import (
    check_csrf,
    clear_session,
    csrf_token,
    current_user,
    issue_session,
    require_user,
)

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
FLASH = "disruptor_flash"


# -- helpers -------------------------------------------------------------------


def _safe_next(path: Optional[str]) -> str:
    """Only local paths: never redirect to another site after login."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path


def _redirect(
    url: str, kind: Optional[str] = None, text: Optional[str] = None
) -> RedirectResponse:
    resp = RedirectResponse(url, status_code=303)
    if text:
        resp.set_cookie(
            FLASH,
            quote(json.dumps({"kind": kind or "ok", "text": text})),
            max_age=60,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return resp


def _render(
    request: Request, template: str, user: Optional[User], status_code: int = 200, **ctx
) -> HTMLResponse:
    flash = None
    raw = request.cookies.get(FLASH)
    if raw:
        try:
            flash = json.loads(unquote(raw))
        except ValueError:
            flash = None
    resp = templates.TemplateResponse(
        request,
        template,
        {
            "user": user,
            "csrf": csrf_token(request),
            "flash": flash,
            "app_name": settings.app_name,
            **ctx,
        },
        status_code=status_code,
    )
    if raw:
        resp.delete_cookie(FLASH, path="/")
    return resp


def _fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return ""
    s = int(round(seconds))
    return (
        f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
        if s >= 3600
        else f"{s // 60}:{s % 60:02d}"
    )


templates.env.filters["duration"] = _fmt_duration

STATE_LABELS = {
    "active": "On air",
    "inactive": "Off air",
    "failed": "Failed",
    "activating": "Starting",
    "deactivating": "Stopping",
}


def _state_label(state: str) -> str:
    return STATE_LABELS.get(state, state.capitalize() if state else "Unknown")


templates.env.filters["state_label"] = _state_label


def _now_playing_text(np: Optional[dict], state: str) -> tuple[str, str]:
    """(sentence, key). The key ignores time left, so it only changes on a new track."""
    if state != "active":
        return "Not on air.", "off"
    if not np:
        return "On air. Track information is unavailable.", "unknown"
    if np["source"] == "live":
        return "A live DJ is on air.", "live"
    if np["source"] == "silence":
        return "Playing silence: the library is empty.", "silence"
    title = np.get("title") or "Untitled track"
    by = f" by {np['artist']}" if np.get("artist") else ""
    left = _fmt_duration(np.get("remaining_seconds"))
    sentence = f"{title}{by}" + (f", {left} left." if left else ".")
    return sentence, f"auto|{np.get('title')}|{np.get('artist')}"


async def _station_for(
    db: AsyncSession, station_id: int, user: User
) -> tuple[Tenant, Station]:
    station = await StationService(db).get_station(station_id)
    if not station or (station.tenant_id != user.tenant_id and not user.is_superuser):
        raise HTTPException(status_code=404)  # don't reveal other tenants' stations
    return await db.get(Tenant, station.tenant_id), station


def _is_admin(user: User) -> bool:
    return user.is_tenant_admin or user.is_superuser


# -- auth --------------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request, next: str = "/", user: Optional[User] = Depends(current_user)
):
    if user:
        return RedirectResponse(_safe_next(next), status_code=303)
    return _render(request, "login.html", None, next=_safe_next(next), form={})


@router.post("/login")
@limiter.limit("5/minute")  # same limiter as the API login: no brute-force side door
async def login_submit(
    request: Request,
    tenant: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    db: AsyncSession = Depends(get_db),
):
    user = None
    if tenant and email and password:
        user = await AuthService(db).authenticate_user(
            tenant.strip(), email.strip(), password
        )
    if not user:
        return _render(
            request,
            "login.html",
            None,
            status_code=401,
            next=_safe_next(next),
            form={"tenant": tenant, "email": email},
            error="That tenant, email and password don't match an account. Check them and try again.",
        )
    resp = RedirectResponse(_safe_next(next), status_code=303)
    issue_session(resp, request, user)
    return resp


@router.post("/logout")
async def logout(
    request: Request, csrf: str = Form(""), user: User = Depends(require_user)
):
    check_csrf(request, csrf)
    invalidate_user_tokens(user.id)  # this and every other session of this user
    resp = _redirect("/login", "ok", "You are signed out.")
    clear_session(resp)
    return resp


# -- stations ----------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def stations_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    query = select(Station).order_by(Station.name)
    if not user.is_superuser:
        query = query.where(Station.tenant_id == user.tenant_id)
    rows = []
    for st in (await db.scalars(query)).all():
        try:
            state = streams.state(st)
        except StreamError:
            state = "unknown"
        np = streams.now_playing(st) if state == "active" else None
        rows.append(
            {
                "station": st,
                "state": state,
                "now": _now_playing_text(np, state)[0],
                "listen": listen_url(st),
            }
        )
    return _render(request, "stations.html", user, rows=rows, is_admin=_is_admin(user))


@router.get("/stations/{station_id}", response_class=HTMLResponse)
async def station_page(
    station_id: int,
    request: Request,
    q: Optional[str] = None,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    tenant, station = await _station_for(db, station_id, user)
    try:
        state = streams.state(station)
    except StreamError:
        state = "unknown"
    np = streams.now_playing(station) if state == "active" else None
    now_text, now_key = _now_playing_text(np, state)
    q = (q or "").strip()[:200]
    tracks, total = await MediaService(db).list_tracks(
        station.id, q or None, limit=500, offset=0
    )
    harbor = None
    if _is_admin(user):
        harbor = {
            "host": settings.harbor_public_host or request.url.hostname,
            "port": station.harbor_port,
            "mount": HARBOR_MOUNT,
            "user": HARBOR_USER,
            "password": station.harbor_password,
        }
    return _render(
        request,
        "station.html",
        user,
        station=station,
        tenant=tenant,
        state=state,
        now_text=now_text,
        now_key=now_key,
        listen=listen_url(station),
        tracks=tracks,
        total=total,
        q=q,
        harbor=harbor,
        is_admin=_is_admin(user),
        allowed_formats=", ".join(settings.media_allowed_formats_list),
        max_mb=settings.media_max_upload_size_mb,
    )


@router.get("/stations/{station_id}/now-playing", response_class=HTMLResponse)
async def now_playing_fragment(
    station_id: int,
    request: Request,
    since: str = "",
    user: Optional[User] = Depends(current_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    if user is None:
        return Response(status_code=204)  # session ended: leave the page as it is
    _, station = await _station_for(db, station_id, user)
    try:
        state = streams.state(station)
    except StreamError:
        state = "unknown"
    text, key = _now_playing_text(
        streams.now_playing(station) if state == "active" else None, state
    )
    if key == since:
        # Unchanged: no swap, so screen readers don't re-announce every poll.
        return Response(status_code=204)
    return _render(request, "_now_playing.html", user, now_text=text, now_key=key)


@router.post("/stations/{station_id}/stream/{action}")
async def stream_action(
    station_id: int,
    action: str,
    request: Request,
    csrf: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    streams: StreamService = Depends(get_stream_service),
):
    check_csrf(request, csrf)
    if not _is_admin(user):
        raise HTTPException(status_code=403)
    tenant, station = await _station_for(db, station_id, user)
    back = f"/stations/{station.id}"
    if action == "skip":
        try:
            result = (
                streams.skip(station) if streams.state(station) == "active" else "off"
            )
        except StreamError as e:
            return _redirect(back, "error", f"Could not skip: {e}")
        messages = {
            "skipped": ("ok", "Skipped to the next track."),
            "live": ("error", "A live DJ is on air; live shows can't be skipped."),
            "nothing": ("error", "Nothing to skip: the station is playing silence."),
            "off": ("error", "The stream isn't running."),
        }
        return _redirect(back, *messages[result])
    if action not in ("start", "stop", "restart"):
        raise HTTPException(status_code=404)
    if action != "stop" and not station.is_active:
        return _redirect(
            back,
            "error",
            "This station is inactive; activate it before starting the stream.",
        )
    try:
        streams.control(tenant, station, action)
    except StreamError as e:
        return _redirect(back, "error", f"Could not {action} the stream: {e}")
    station.stream_enabled = action != "stop"
    await db.commit()
    done = {
        "start": "The stream is starting.",
        "stop": "The stream is stopped.",
        "restart": "The stream is restarting.",
    }
    return _redirect(back, "ok", done[action])


# -- library -------------------------------------------------------------------


@router.post("/stations/{station_id}/tracks")
async def upload_track(
    station_id: int,
    request: Request,
    csrf: str = Form(""),
    file: UploadFile = File(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    if not _is_admin(user):
        raise HTTPException(status_code=403)
    tenant, station = await _station_for(db, station_id, user)
    # No #fragment: browsers apply it after load and reset focus, so the
    # result message (focused by disruptor.js) would never be read out.
    back = f"/stations/{station.id}"
    if not file.filename:
        return _redirect(back, "error", "Choose an audio file to upload.")
    try:
        track = await MediaService(db).add_track(
            tenant, station, file.file, file.filename
        )
    except DuplicateTrack:
        return _redirect(back, "error", f"{file.filename} is already in the library.")
    except MediaError as e:
        return _redirect(back, "error", f"Could not add {file.filename}: {e}")
    finally:
        await file.close()
    name = track.title or track.original_filename
    return _redirect(back, "ok", f"Added {name} to the library.")


@router.get(
    "/stations/{station_id}/tracks/{track_id}/delete", response_class=HTMLResponse
)
async def confirm_delete(
    station_id: int,
    track_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    if not _is_admin(user):
        raise HTTPException(status_code=403)
    _, station = await _station_for(db, station_id, user)
    track = await MediaService(db).get_track(station.id, track_id)
    if not track:
        raise HTTPException(status_code=404)
    return _render(request, "confirm_delete.html", user, station=station, track=track)


@router.post("/stations/{station_id}/tracks/{track_id}/delete")
async def delete_track(
    station_id: int,
    track_id: int,
    request: Request,
    csrf: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    check_csrf(request, csrf)
    if not _is_admin(user):
        raise HTTPException(status_code=403)
    tenant, station = await _station_for(db, station_id, user)
    service = MediaService(db)
    track = await service.get_track(station.id, track_id)
    if not track:
        raise HTTPException(status_code=404)
    name = track.title or track.original_filename
    await service.delete_track(tenant, station, track)
    return _redirect(f"/stations/{station.id}", "ok", f"Deleted {name}.")
