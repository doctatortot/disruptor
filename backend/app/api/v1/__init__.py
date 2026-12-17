"""
API v1 Routes
"""

from fastapi import APIRouter

from app.api.v1 import auth, tenants, users, stations, streams, tracks

api_router = APIRouter()

# Include route modules
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(tenants.router, prefix="/tenants", tags=["tenants"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(stations.router, prefix="/stations", tags=["stations"])
api_router.include_router(streams.router, prefix="/stations", tags=["streams"])
api_router.include_router(tracks.router, prefix="/stations", tags=["tracks"])
