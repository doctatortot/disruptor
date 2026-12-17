"""
User Management API Endpoints

Endpoints for managing users within the authenticated tenant.
"""

from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.models.user import User
from app.api.deps import get_current_user, get_current_tenant_admin
from app.schemas.user import UserCreate, UserUpdate, UserResponse
from app.services.user_service import UserService

router = APIRouter()


def _guard_target(target: User, current_user: User) -> None:
    """Only a superuser may change or delete a superuser."""
    if target.is_superuser and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    request: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Create a new user in the current tenant.

    Requires tenant admin privileges.
    """
    user_service = UserService(db)

    try:
        user = await user_service.create_user(
            email=request.email,
            password=request.password,
            full_name=request.full_name,
            is_tenant_admin=request.is_tenant_admin,
            tenant_id=current_user.tenant_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return user


@router.get("", response_model=List[UserResponse])
async def list_users(
    skip: int = 0,
    limit: int = 100,
    is_active: bool = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    List users in the current tenant.

    Requires tenant admin privileges.
    """
    user_service = UserService(db)

    users = await user_service.list_users(
        tenant_id=current_user.tenant_id, skip=skip, limit=limit, is_active=is_active
    )

    return users


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(current_user: User = Depends(get_current_user)):
    """
    Get current authenticated user's information.
    """
    return current_user


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Get user by ID within the current tenant.

    Requires tenant admin privileges.
    """
    user_service = UserService(db)

    user = await user_service.get_user(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found"
        )

    # Ensure user belongs to current tenant
    if user.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    return user


@router.patch("/me", response_model=UserResponse)
async def update_current_user(
    request: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Update current authenticated user's information.

    Users can update their own email, full_name, and password.
    Cannot change is_tenant_admin or is_active on themselves.
    """
    user_service = UserService(db)

    try:
        user = await user_service.update_user(
            user_id=current_user.id,
            email=request.email,
            full_name=request.full_name,
            password=request.password,
            # Don't allow self-modification of admin status or active status
            is_tenant_admin=None,
            is_active=None,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    return user


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: int,
    request: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Update user by ID.

    Requires tenant admin privileges.
    """
    user_service = UserService(db)

    # Get user to verify tenant
    user = await user_service.get_user(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found"
        )

    # Ensure user belongs to current tenant
    if user.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )
    _guard_target(user, current_user)
    if user.id == current_user.id and (
        request.is_tenant_admin is False or request.is_active is False
    ):
        # Otherwise the last admin can lock a tenant out of its own admin.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You can't remove your own admin role or disable yourself",
        )

    try:
        updated_user = await user_service.update_user(
            user_id=user_id,
            email=request.email,
            full_name=request.full_name,
            password=request.password,
            is_tenant_admin=request.is_tenant_admin,
            is_active=request.is_active,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return updated_user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_tenant_admin),
):
    """
    Delete user by ID.

    Requires tenant admin privileges.
    Cannot delete yourself.
    """
    # Prevent self-deletion
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete yourself"
        )

    user_service = UserService(db)

    # Get user to verify tenant
    user = await user_service.get_user(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found"
        )

    # Ensure user belongs to current tenant
    if user.tenant_id != current_user.tenant_id and not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )
    _guard_target(user, current_user)

    deleted = await user_service.delete_user(user_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found"
        )
