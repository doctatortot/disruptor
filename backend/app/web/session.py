"""
Web UI sessions and CSRF protection.

The browser session is a signed access token (the same kind the API uses,
so logout's token revocation applies) in an HttpOnly, SameSite=Lax cookie,
Secure whenever the request came in over HTTPS.

CSRF: SameSite=Lax already stops cross-site POSTs carrying the cookie. As
defence in depth every state-changing request must also carry a token
derived from the session (HMAC), checked server-side. Nothing is stored.
"""

import hashlib
import hmac
from datetime import timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import create_access_token, decode_token
from app.db.models.user import User
from app.db.session import get_db

COOKIE = "disruptor_session"
SESSION_HOURS = 12


class LoginRequired(Exception):
    """Raised by require_user; the app turns it into a redirect to /login."""

    def __init__(self, next_path: str = "/"):
        self.next_path = next_path


class CSRFError(Exception):
    """A state-changing request without a valid CSRF token."""


def issue_session(response, request: Request, user: User) -> None:
    token = create_access_token(
        {"sub": str(user.id), "typ": "web"},
        expires_delta=timedelta(hours=SESSION_HOURS),
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_HOURS * 3600,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )


def clear_session(response) -> None:
    response.delete_cookie(COOKIE, path="/")


def csrf_token(request: Request) -> str:
    """Token bound to this session; empty when there is no session."""
    session = request.cookies.get(COOKIE, "")
    if not session:
        return ""
    mac = hmac.new(
        settings.secret_key.encode(), b"csrf:" + session.encode(), hashlib.sha256
    )
    return mac.hexdigest()[:40]


def check_csrf(request: Request, submitted: Optional[str]) -> None:
    expected = csrf_token(request)
    if not expected or not submitted or not hmac.compare_digest(expected, submitted):
        raise CSRFError()


async def current_user(
    request: Request, db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """The signed-in user, or None (expired, revoked, missing, inactive)."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    data = decode_token(token)  # also rejects tokens revoked by logout
    if not data or data.get("typ") != "web":
        return None
    try:
        user_id = int(data.get("sub"))
    except (TypeError, ValueError):
        return None
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        return None
    return user


async def require_user(
    request: Request, user: Optional[User] = Depends(current_user)
) -> User:
    if user is None:
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        raise LoginRequired(path)
    return user


def login_url(next_path: str) -> str:
    return "/login?next=" + quote(next_path, safe="/")
