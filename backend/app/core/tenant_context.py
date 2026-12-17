"""
Tenant Context Management

Thread-safe tenant context for multi-tenant queries.
"""

from contextvars import ContextVar
from typing import Optional

# Thread-safe tenant context variable
_tenant_context: ContextVar[Optional[int]] = ContextVar("tenant_id", default=None)


def set_tenant_context(tenant_id: int) -> None:
    """
    Set the current tenant context.

    Args:
        tenant_id: ID of the tenant
    """
    _tenant_context.set(tenant_id)


def get_tenant_context() -> Optional[int]:
    """
    Get the current tenant context.

    Returns:
        Tenant ID or None if no context set
    """
    return _tenant_context.get()


def clear_tenant_context() -> None:
    """Clear the tenant context"""
    _tenant_context.set(None)
