"""
Authentication Service

User authentication, login, token generation.
"""

from typing import Optional
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.core.security import (
    verify_password,
    create_access_token,
    create_refresh_token,
)
from app.config import settings


class AuthService:
    """Service for user authentication"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def authenticate_user(
        self, tenant_slug: str, email: str, password: str
    ) -> Optional[User]:
        """
        Authenticate user by tenant, email and password.

        Emails are unique per tenant (uq_tenant_email), so the lookup must be
        scoped to a tenant or it can match several users.

        Args:
            tenant_slug: Slug of the tenant the user belongs to
            email: User email
            password: Plain text password

        Returns:
            User if authenticated, None otherwise
        """
        result = await self.db.execute(
            select(User)
            .join(Tenant, Tenant.id == User.tenant_id)
            .where(
                Tenant.slug == tenant_slug,
                Tenant.is_active.is_(True),
                User.email == email,
            )
        )
        user = result.scalar_one_or_none()

        if not user:
            return None

        # Verify password
        if not verify_password(password, user.hashed_password):
            return None

        # Check if user is active
        if not user.is_active:
            return None

        return user

    async def create_tokens(self, user: User) -> dict:
        """
        Create access and refresh tokens for user.

        Args:
            user: User to create tokens for

        Returns:
            Dict with access_token and refresh_token
        """
        # Create access token (user_id as string per JWT spec)
        access_token = create_access_token(
            data={"sub": str(user.id)},
            expires_delta=timedelta(minutes=settings.jwt_access_token_expire_minutes),
        )

        # Create refresh token (user_id as string per JWT spec)
        refresh_token = create_refresh_token(data={"sub": str(user.id)})

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
        }

    async def refresh_access_token(self, user_id: int) -> dict:
        """
        Create new access token from refresh token.

        Args:
            user_id: User ID from refresh token

        Returns:
            Dict with new access_token

        Raises:
            ValueError: If user not found or inactive
        """
        # Get user
        result = await self.db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()

        if not user:
            raise ValueError("User not found")

        if not user.is_active:
            raise ValueError("User account is inactive")

        # Create new access token (user_id as string per JWT spec)
        access_token = create_access_token(
            data={"sub": str(user.id)},
            expires_delta=timedelta(minutes=settings.jwt_access_token_expire_minutes),
        )

        return {"access_token": access_token, "token_type": "bearer"}
