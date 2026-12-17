"""
Tenant Management API Endpoints

Superuser-only endpoints for managing tenants.
"""

from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.models.user import User
from app.api.deps import get_current_superuser
from app.schemas.tenant import (
    TenantCreate,
    TenantUpdate,
    TenantResponse,
    TenantStorageStats,
)
from app.schemas.user import UserCreate, UserResponse
from app.services.tenant_service import TenantService
from app.services.user_service import UserService
from app.utils.zfs import ZFSError

router = APIRouter()


@router.post("", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    request: TenantCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Create a new tenant.

    Requires superuser privileges.
    Creates database record and ZFS dataset.
    """
    # Generate slug from name if not provided
    slug = request.slug
    if not slug:
        # Convert name to slug (lowercase, replace spaces with hyphens)
        slug = request.name.lower().replace(" ", "-")
        # Remove special characters
        slug = "".join(c for c in slug if c.isalnum() or c == "-")

    tenant_service = TenantService(db)

    try:
        tenant = await tenant_service.create_tenant(
            slug=slug,
            name=request.name,
            storage_quota_gb=request.storage_quota_gb,
            max_stations=request.max_stations,
            subscription_tier=request.subscription_tier,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ZFSError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"ZFS error: {str(e)}",
        )

    return tenant


@router.get("", response_model=List[TenantResponse])
async def list_tenants(
    skip: int = 0,
    limit: int = 100,
    is_active: bool = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    List all tenants.

    Requires superuser privileges.
    """
    tenant_service = TenantService(db)

    tenants = await tenant_service.list_tenants(
        skip=skip, limit=limit, is_active=is_active
    )

    return tenants


@router.post(
    "/{tenant_id}/admins",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_tenant_admin(
    tenant_id: int,
    request: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Create a tenant admin in the given tenant.

    Requires superuser privileges. This is how a new tenant gets its first
    admin: POST /users always creates users in the caller's own tenant.
    The created user is always a tenant admin (is_tenant_admin is forced).
    """
    if not await TenantService(db).get_tenant(tenant_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant {tenant_id} not found",
        )

    try:
        return await UserService(db).create_user(
            email=request.email,
            password=request.password,
            full_name=request.full_name,
            is_tenant_admin=True,
            tenant_id=tenant_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/{tenant_id}", response_model=TenantResponse)
async def get_tenant(
    tenant_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Get tenant by ID.

    Requires superuser privileges.
    """
    tenant_service = TenantService(db)

    tenant = await tenant_service.get_tenant(tenant_id)

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant {tenant_id} not found",
        )

    return tenant


@router.get("/by-slug/{slug}", response_model=TenantResponse)
async def get_tenant_by_slug(
    slug: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Get tenant by slug.

    Requires superuser privileges.
    """
    tenant_service = TenantService(db)

    tenant = await tenant_service.get_tenant_by_slug(slug)

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Tenant '{slug}' not found"
        )

    return tenant


@router.patch("/{tenant_id}", response_model=TenantResponse)
async def update_tenant(
    tenant_id: int,
    request: TenantUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Update tenant.

    Requires superuser privileges.
    Updates database and ZFS quota if storage_quota_gb changed.
    """
    tenant_service = TenantService(db)

    try:
        tenant = await tenant_service.update_tenant(
            tenant_id=tenant_id,
            name=request.name,
            storage_quota_gb=request.storage_quota_gb,
            max_stations=request.max_stations,
            subscription_tier=request.subscription_tier,
            is_active=request.is_active,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant {tenant_id} not found",
        )

    return tenant


@router.delete("/{tenant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tenant(
    tenant_id: int,
    force: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Delete tenant.

    Requires superuser privileges.
    Deletes database record and ZFS dataset.

    Args:
        tenant_id: Tenant ID
        force: Force deletion even if tenant has stations
    """
    tenant_service = TenantService(db)

    try:
        deleted = await tenant_service.delete_tenant(tenant_id=tenant_id, force=force)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant {tenant_id} not found",
        )


@router.get("/{tenant_id}/storage", response_model=TenantStorageStats)
async def get_tenant_storage_stats(
    tenant_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Get ZFS storage statistics for tenant.

    Requires superuser privileges.
    """
    tenant_service = TenantService(db)

    try:
        stats = await tenant_service.get_storage_stats(tenant_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not stats:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant {tenant_id} not found",
        )

    return stats


@router.post("/{tenant_id}/snapshot", status_code=status.HTTP_201_CREATED)
async def create_tenant_snapshot(
    tenant_id: int,
    snapshot_name: str = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_superuser),
):
    """
    Create ZFS snapshot for tenant.

    Requires superuser privileges.
    """
    tenant_service = TenantService(db)

    try:
        snapshot_path = await tenant_service.create_snapshot(
            tenant_id=tenant_id, snapshot_name=snapshot_name
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ZFSError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"ZFS error: {str(e)}",
        )

    return {"snapshot_path": snapshot_path, "message": "Snapshot created successfully"}
