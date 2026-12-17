"""
User Schemas
"""

import re
from typing import Optional
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator


class UserBase(BaseModel):
    """Base user fields"""

    email: EmailStr
    full_name: Optional[str] = Field(None, max_length=255)


def validate_password_complexity(password: str) -> str:
    """
    Validate password meets complexity requirements.

    Requirements:
    - Minimum 12 characters
    - At least one uppercase letter
    - At least one lowercase letter
    - At least one digit
    - At least one special character
    """
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters long")

    if not re.search(r"[A-Z]", password):
        raise ValueError("Password must contain at least one uppercase letter")

    if not re.search(r"[a-z]", password):
        raise ValueError("Password must contain at least one lowercase letter")

    if not re.search(r"\d", password):
        raise ValueError("Password must contain at least one digit")

    if not re.search(r"[!@#$%^&*(),.?\":{}|<>_\-+=\[\]\\;'/`~]", password):
        raise ValueError("Password must contain at least one special character")

    # Check for common weak patterns
    common_patterns = [
        r"^password",
        r"^123456",
        r"^qwerty",
        r"^admin",
        r"^letmein",
        r"(.)\1{3,}",  # Same character repeated 4+ times
    ]
    for pattern in common_patterns:
        if re.search(pattern, password.lower()):
            raise ValueError("Password is too common or contains repeated characters")

    return password


class UserCreate(UserBase):
    """Create user request"""

    password: str = Field(..., min_length=12, max_length=100)
    is_tenant_admin: bool = False

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return validate_password_complexity(v)


class UserUpdate(BaseModel):
    """Update user request"""

    email: Optional[EmailStr] = None
    full_name: Optional[str] = Field(None, max_length=255)
    password: Optional[str] = Field(None, min_length=12, max_length=100)
    is_tenant_admin: Optional[bool] = None
    is_active: Optional[bool] = None

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            return validate_password_complexity(v)
        return v


class UserResponse(UserBase):
    """User response"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: int
    is_tenant_admin: bool
    is_superuser: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime
