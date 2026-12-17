"""
Tenant Schemas
"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class TenantBase(BaseModel):
    """Base tenant fields"""

    name: str = Field(..., min_length=1, max_length=255)
    slug: Optional[str] = Field(
        None, min_length=1, max_length=100, pattern=r"^[a-z0-9-]+$"
    )


class TenantCreate(TenantBase):
    """Create tenant request"""

    storage_quota_gb: Optional[int] = Field(None, ge=1, le=10000)
    max_stations: Optional[int] = Field(5, ge=1, le=100)
    subscription_tier: Optional[str] = None


class TenantUpdate(BaseModel):
    """Update tenant request"""

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    storage_quota_gb: Optional[int] = Field(None, ge=1, le=10000)
    max_stations: Optional[int] = Field(None, ge=1, le=100)
    subscription_tier: Optional[str] = None
    is_active: Optional[bool] = None


class TenantResponse(TenantBase):
    """Tenant response"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    storage_quota_gb: int
    max_stations: int
    subscription_tier: Optional[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class TenantStorageStats(BaseModel):
    """ZFS storage statistics for tenant"""

    tenant_id: int
    slug: str
    used_bytes: int
    used_gb: float
    available_bytes: int
    available_gb: float
    quota_bytes: int
    quota_gb: int
    percentage_used: float
    compression_ratio: str
