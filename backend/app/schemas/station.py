"""
Station Schemas
"""

from typing import Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class StationBase(BaseModel):
    """Base station fields"""

    name: str = Field(..., min_length=1, max_length=255)
    short_name: str = Field(..., min_length=1, max_length=50, pattern=r"^[a-z0-9_-]+$")
    description: Optional[str] = None


class StationCreate(StationBase):
    """Create station request"""

    liquidsoap_port: Optional[int] = Field(None, ge=1024, le=65535)
    harbor_port: Optional[int] = Field(None, ge=1024, le=65535)
    icecast_mount_point: Optional[str] = Field(None, max_length=100)
    settings: Optional[Dict[str, Any]] = None
    branding: Optional[Dict[str, Any]] = None


class StationUpdate(BaseModel):
    """Update station request"""

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    short_name: Optional[str] = Field(
        None, min_length=1, max_length=50, pattern=r"^[a-z0-9_-]+$"
    )
    description: Optional[str] = None
    icecast_mount_point: Optional[str] = Field(None, max_length=100)
    settings: Optional[Dict[str, Any]] = None
    branding: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None


class StationResponse(StationBase):
    """Station response"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: int
    liquidsoap_port: int
    harbor_port: int
    icecast_mount_point: Optional[str]
    settings: Dict[str, Any]
    branding: Dict[str, Any]
    is_active: bool
    created_at: datetime
    updated_at: datetime
