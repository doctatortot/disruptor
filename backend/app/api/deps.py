"""
API Dependencies

FastAPI dependency injection for authentication, database sessions, etc.
"""

from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.core.tenant_context import set_tenant_context
from app.db.session import get_db
from app.db.models.user import User

# HTTP Bearer token scheme
security = HTTPBearer()
optional_security = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Get current authenticated user from JWT token.

    Args:
        credentials: Bearer token from request
        db: Database session

    Returns:
        Current user

    Raises:
        HTTPException: If token is invalid or user not found
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    # Decode token
    token_data = decode_token(credentials.credentials)

    if token_data is None:
        raise credentials_exception

    # Get user ID from token (stored as string per JWT spec)
    user_id_str = token_data.get("sub")

    if user_id_str is None:
        raise credentials_exception

    # Convert to integer for database query
    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError):
        raise credentials_exception

    # Fetch user from database
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive"
        )

    # Set tenant context for this request
    if not user.is_superuser:
        set_tenant_context(user.tenant_id)

    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Get current active user.

    Args:
        current_user: User from get_current_user

    Returns:
        Current user if active

    Raises:
        HTTPException: If user is not active
    """
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive"
        )
    return current_user


async def get_current_superuser(current_user: User = Depends(get_current_user)) -> User:
    """
    Get current superuser (system admin).

    Args:
        current_user: User from get_current_user

    Returns:
        Current user if superuser

    Raises:
        HTTPException: If user is not superuser
    """
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges (superuser required)",
        )
    return current_user


async def get_current_tenant_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Get current tenant admin.

    Args:
        current_user: User from get_current_user

    Returns:
        Current user if tenant admin or superuser

    Raises:
        HTTPException: If user is not tenant admin
    """
    if not (current_user.is_superuser or current_user.is_tenant_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges (tenant admin required)",
        )
    return current_user


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """
    Get current authenticated user if token provided, None otherwise.

    This is useful for endpoints that have different behavior for authenticated
    vs unauthenticated users (e.g., logout).

    Args:
        credentials: Optional Bearer token from request
        db: Database session

    Returns:
        Current user if valid token provided, None otherwise
    """
    if credentials is None:
        return None

    token_data = decode_token(credentials.credentials)
    if token_data is None:
        return None

    user_id_str = token_data.get("sub")
    if user_id_str is None:
        return None

    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError):
        return None

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        return None

    if not user.is_superuser:
        set_tenant_context(user.tenant_id)

    return user
