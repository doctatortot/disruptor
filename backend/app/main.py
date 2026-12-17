"""
Disruptor - Main FastAPI Application

Entry point for the radio automation system.
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from app.config import settings
from app.db.session import engine
from app.api.v1 import api_router
from app.web.admin import router as web_admin_router
from app.web.routes import router as web_router
from app.web.routes import templates as web_templates
from app.web.session import CSRFError, LoginRequired, login_url

# Rate limiter configuration
limiter = Limiter(key_func=get_remote_address, default_limits=["200/minute"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan events for startup and shutdown.
    """
    # Startup
    print(f"🚀 Starting {settings.app_name} v{app.version}")
    print(f"📊 Environment: {settings.app_env}")
    print(
        f"🗄️  Database: {settings.database_url.split('@')[1] if '@' in settings.database_url else settings.database_url}"
    )

    yield

    # Shutdown
    print(f"👋 Shutting down {settings.app_name}")
    await engine.dispose()


# Create FastAPI app
app = FastAPI(
    title=settings.app_name,
    description="Internet Radio Automation Platform - Built to Disrupt",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

# Add rate limiter to app state
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=settings.cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routes
app.include_router(api_router, prefix="/api/v1")

# Web UI (server-rendered pages at /, assets at /static)
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).parent / "web" / "static")),
    name="static",
)
# Management pages first: /stations/new must win over /stations/{station_id}.
app.include_router(web_admin_router)
app.include_router(web_router)


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, exc: LoginRequired):
    return RedirectResponse(login_url(exc.next_path), status_code=303)


@app.exception_handler(CSRFError)
async def _csrf_failed(request: Request, exc: CSRFError):
    return web_templates.TemplateResponse(
        request,
        "error.html",
        {
            "user": None,
            "csrf": "",
            "flash": None,
            "app_name": settings.app_name,
            "heading": "Please try again",
            "message": "That form had expired or didn't come from this site. Go back, reload the page and try again.",
        },
        status_code=403,
    )


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    # The JSON API keeps FastAPI's JSON errors; web pages get a readable page.
    if request.url.path.startswith(("/api", "/static")) or exc.status_code not in (
        403,
        404,
    ):
        return await http_exception_handler(request, exc)
    heading, message = (
        ("Not found", "That page doesn't exist, or you don't have access to it.")
        if exc.status_code == 404
        else ("Not allowed", "Your account can't do that. Ask a tenant admin.")
    )
    return web_templates.TemplateResponse(
        request,
        "error.html",
        {
            "user": None,
            "csrf": "",
            "flash": None,
            "app_name": settings.app_name,
            "heading": heading,
            "message": message,
        },
        status_code=exc.status_code,
    )


@app.get("/api")
async def root():
    """API information"""
    return {
        "name": settings.app_name,
        "version": app.version,
        "description": "Internet Radio Automation Platform",
        "docs": "/api/docs",
    }


@app.get("/health")
async def health_check():
    """
    Health check endpoint.

    Verifies connectivity to database and Redis.
    Returns 503 if any service is unhealthy.
    """
    import redis.asyncio as aioredis
    from sqlalchemy import text

    checks = {}
    overall_healthy = True

    # Check database
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "healthy"
    except Exception as e:
        checks["database"] = f"unhealthy: {str(e)}"
        overall_healthy = False

    # Check Redis
    try:
        redis_client = aioredis.from_url(settings.redis_url)
        await redis_client.ping()
        await redis_client.aclose()
        checks["redis"] = "healthy"
    except Exception as e:
        checks["redis"] = f"unhealthy: {str(e)}"
        overall_healthy = False

    response_data = {
        "status": "healthy" if overall_healthy else "unhealthy",
        "version": app.version,
        "checks": checks,
    }

    if not overall_healthy:
        return JSONResponse(status_code=503, content=response_data)

    return response_data


# API routes are mounted via app.api.v1.api_router
# Available endpoints:
# - POST   /api/v1/auth/login
# - POST   /api/v1/auth/refresh
# - POST   /api/v1/auth/logout
# - GET    /api/v1/tenants
# - POST   /api/v1/tenants
# - GET    /api/v1/tenants/{id}
# - PATCH  /api/v1/tenants/{id}
# - DELETE /api/v1/tenants/{id}
# - GET    /api/v1/tenants/{id}/storage
# - POST   /api/v1/tenants/{id}/snapshot


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )
