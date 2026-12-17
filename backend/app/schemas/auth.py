"""
Authentication Schemas
"""

from typing import Optional
from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    """Login request with tenant slug, email and password.

    Emails are unique per tenant, not globally, so login must name the tenant.
    """

    tenant: str = Field(..., min_length=1, max_length=100, description="Tenant slug")
    email: EmailStr
    password: str = Field(..., min_length=8)


class Token(BaseModel):
    """JWT token response"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class AccessTokenResponse(BaseModel):
    """Access token response (used by refresh endpoint)"""

    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    """Data extracted from JWT token"""

    user_id: Optional[int] = None


class RefreshTokenRequest(BaseModel):
    """Request to refresh access token"""

    refresh_token: str
