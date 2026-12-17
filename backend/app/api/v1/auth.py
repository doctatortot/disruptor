"""
Authentication API Endpoints
"""

from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.db.session import get_db
from app.schemas.auth import (
    AccessTokenResponse,
    LoginRequest,
    RefreshTokenRequest,
    Token,
)
from app.services.auth_service import AuthService
from app.core.security import decode_token

router = APIRouter()

# Rate limiter for auth endpoints
limiter = Limiter(key_func=get_remote_address)


@router.post("/login", response_model=Token)
@limiter.limit("5/minute")
async def login(
    request: Request,
    login_data: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Login with tenant slug, email and password.

    Returns JWT access and refresh tokens.

    Rate limited to 5 requests per minute to prevent brute force attacks.
    """
    auth_service = AuthService(db)

    user = await auth_service.authenticate_user(
        tenant_slug=login_data.tenant,
        email=login_data.email,
        password=login_data.password,
    )

    # One generic message: don't reveal whether the tenant or email exists.
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect tenant, email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Create tokens
    tokens = await auth_service.create_tokens(user)

    return tokens


@router.post("/refresh", response_model=AccessTokenResponse)
async def refresh_token(
    request: RefreshTokenRequest, db: AsyncSession = Depends(get_db)
):
    """
    Refresh access token using refresh token.

    Returns new access token.
    """
    # Decode refresh token
    token_data = decode_token(request.refresh_token)

    if not token_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Check token type
    if token_data.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id_str = token_data.get("sub")

    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Convert to integer (JWT stores user_id as string)
    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user ID in token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Create new tokens
    auth_service = AuthService(db)

    try:
        tokens = await auth_service.refresh_access_token(user_id)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(e),
            headers={"WWW-Authenticate": "Bearer"},
        )

    return tokens


@router.post("/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Logout current user.

    Invalidates all existing tokens for the user by incrementing their
    token version in Redis. Any tokens issued before this will be rejected.
    """
    from app.core.security import invalidate_user_tokens

    # Try to get current user from token
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        token_data = decode_token(token, verify_version=False)
        if token_data and "sub" in token_data:
            try:
                user_id = int(token_data["sub"])
                invalidate_user_tokens(user_id)
            except (ValueError, TypeError):
                pass

    return {"message": "Successfully logged out"}
