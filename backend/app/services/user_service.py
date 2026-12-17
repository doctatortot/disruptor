"""
User Service

User management within tenants.
"""

from typing import Optional, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.core.security import get_password_hash, invalidate_user_tokens
from app.core.tenant_context import get_tenant_context


class UserService:
    """Service for user management"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_user(
        self,
        email: str,
        password: str,
        full_name: Optional[str] = None,
        is_tenant_admin: bool = False,
        tenant_id: Optional[int] = None,
    ) -> User:
        """
        Create new user.

        Args:
            email: User email
            password: Plain text password
            full_name: User's full name
            is_tenant_admin: Whether user is tenant admin
            tenant_id: Tenant ID (uses context if not provided)

        Returns:
            Created user

        Raises:
            ValueError: If user already exists or tenant_id not provided/available
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            raise ValueError("tenant_id is required")

        # Check if user exists
        existing = await self.get_user_by_email(email, tenant_id)
        if existing:
            raise ValueError(f"User with email '{email}' already exists in this tenant")

        # Hash password
        hashed_password = get_password_hash(password)

        # Create user
        user = User(
            tenant_id=tenant_id,
            email=email,
            hashed_password=hashed_password,
            full_name=full_name,
            is_tenant_admin=is_tenant_admin,
            is_active=True,
        )

        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)

        return user

    async def get_user(self, user_id: int) -> Optional[User]:
        """
        Get user by ID.

        Args:
            user_id: User ID

        Returns:
            User or None if not found
        """
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_user_by_email(
        self, email: str, tenant_id: Optional[int] = None
    ) -> Optional[User]:
        """
        Get user by email within tenant.

        Args:
            email: User email
            tenant_id: Tenant ID (uses context if not provided)

        Returns:
            User or None if not found
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            # If no tenant context, search globally (for superuser operations)
            result = await self.db.execute(select(User).where(User.email == email))
        else:
            result = await self.db.execute(
                select(User).where(User.email == email, User.tenant_id == tenant_id)
            )

        return result.scalar_one_or_none()

    async def list_users(
        self,
        tenant_id: Optional[int] = None,
        skip: int = 0,
        limit: int = 100,
        is_active: Optional[bool] = None,
    ) -> List[User]:
        """
        List users within tenant.

        Args:
            tenant_id: Tenant ID (uses context if not provided)
            skip: Number of records to skip
            limit: Maximum number of records to return
            is_active: Filter by active status

        Returns:
            List of users
        """
        # Get tenant ID from context if not provided
        if tenant_id is None:
            tenant_id = get_tenant_context()

        if tenant_id is None:
            raise ValueError("tenant_id is required")

        query = select(User).where(User.tenant_id == tenant_id)

        if is_active is not None:
            query = query.where(User.is_active == is_active)

        query = query.offset(skip).limit(limit).order_by(User.created_at.desc())

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def update_user(
        self,
        user_id: int,
        email: Optional[str] = None,
        full_name: Optional[str] = None,
        password: Optional[str] = None,
        is_tenant_admin: Optional[bool] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[User]:
        """
        Update user.

        Args:
            user_id: User ID
            email: New email
            full_name: New full name
            password: New password (plain text, will be hashed)
            is_tenant_admin: New tenant admin status
            is_active: New active status

        Returns:
            Updated user or None if not found
        """
        user = await self.get_user(user_id)

        if not user:
            return None

        # Update fields
        if email is not None:
            # Check if email already exists
            existing = await self.get_user_by_email(email, user.tenant_id)
            if existing and existing.id != user_id:
                raise ValueError(f"Email '{email}' already in use")
            user.email = email

        if full_name is not None:
            user.full_name = full_name

        # Track if we need to invalidate tokens
        should_invalidate_tokens = False

        if password is not None:
            user.hashed_password = get_password_hash(password)
            should_invalidate_tokens = True  # Invalidate on password change

        if is_tenant_admin is not None:
            user.is_tenant_admin = is_tenant_admin

        if is_active is not None:
            user.is_active = is_active
            if not is_active:
                should_invalidate_tokens = True  # Invalidate on deactivation

        await self.db.commit()
        await self.db.refresh(user)

        # Invalidate existing tokens if needed
        if should_invalidate_tokens:
            invalidate_user_tokens(user.id)

        return user

    async def delete_user(self, user_id: int) -> bool:
        """
        Delete user.

        Args:
            user_id: User ID

        Returns:
            True if deleted, False if not found
        """
        user = await self.get_user(user_id)

        if not user:
            return False

        # Invalidate all existing tokens before deletion
        invalidate_user_tokens(user_id)

        await self.db.delete(user)
        await self.db.commit()

        return True
