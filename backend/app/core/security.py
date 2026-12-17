"""
Security utilities

JWT token generation, password hashing, and authentication.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
import redis

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.config import settings

# Password hashing context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Redis client for token versioning
_redis_client = None


def get_redis_client():
    """Get or create Redis client for token management"""
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(settings.redis_url)
    return _redis_client


def get_token_version(user_id: int) -> int:
    """Get current token version for a user"""
    try:
        r = get_redis_client()
        version = r.get(f"token_version:{user_id}")
        return int(version) if version else 0
    except Exception:
        # If Redis is unavailable, return 0 (allows token)
        return 0


def invalidate_user_tokens(user_id: int) -> int:
    """
    Invalidate all existing tokens for a user by incrementing their token version.

    Call this when:
    - User changes password
    - User account is deactivated
    - User explicitly logs out
    - Admin revokes user sessions

    Returns:
        New token version
    """
    try:
        r = get_redis_client()
        new_version = r.incr(f"token_version:{user_id}")
        return new_version
    except Exception:
        # If Redis is unavailable, return -1 to indicate error
        return -1


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a password against a hash.

    Args:
        plain_password: Plain text password
        hashed_password: Hashed password from database

    Returns:
        True if password matches
    """
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """
    Hash a password.

    Args:
        password: Plain text password

    Returns:
        Hashed password
    """
    return pwd_context.hash(password)


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    include_version: bool = True,
) -> str:
    """
    Create JWT access token.

    Args:
        data: Data to encode in token (e.g., {"sub": user_id})
        expires_delta: Token expiration time
        include_version: Include token version for revocation support

    Returns:
        Encoded JWT token
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.jwt_access_token_expire_minutes
        )

    to_encode.update({"exp": expire})

    # Include token version for revocation support
    if include_version and "sub" in data:
        try:
            user_id = int(data["sub"])
            to_encode["token_version"] = get_token_version(user_id)
        except (ValueError, TypeError):
            pass

    encoded_jwt = jwt.encode(
        to_encode, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )

    return encoded_jwt


def create_refresh_token(data: dict) -> str:
    """
    Create JWT refresh token.

    Args:
        data: Data to encode in token

    Returns:
        Encoded JWT refresh token
    """
    to_encode = data.copy()

    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.jwt_refresh_token_expire_days
    )

    to_encode.update({"exp": expire, "type": "refresh"})

    # Include token version for revocation support
    if "sub" in data:
        try:
            user_id = int(data["sub"])
            to_encode["token_version"] = get_token_version(user_id)
        except (ValueError, TypeError):
            pass

    encoded_jwt = jwt.encode(
        to_encode, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )

    return encoded_jwt


def decode_token(token: str, verify_version: bool = True) -> Optional[dict]:
    """
    Decode and verify JWT token.

    Args:
        token: JWT token string
        verify_version: Check if token version is still valid

    Returns:
        Decoded token payload or None if invalid/revoked

    Raises:
        JWTError: If token is invalid
    """
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )

        # Verify token version if present
        if verify_version and "sub" in payload and "token_version" in payload:
            try:
                user_id = int(payload["sub"])
                token_version = payload["token_version"]
                current_version = get_token_version(user_id)

                # Token is revoked if its version is older than current
                if token_version < current_version:
                    return None
            except (ValueError, TypeError):
                pass

        return payload
    except JWTError:
        return None
