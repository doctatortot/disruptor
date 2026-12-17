"""
Disruptor Configuration

Pydantic settings management with environment variable support.
"""

from typing import List, Optional
from pydantic import Field, validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Disruptor"
    app_env: str = "production"
    debug: bool = False
    secret_key: str = Field(..., min_length=32)

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_workers: int = 4

    # Database
    database_url: str
    database_pool_size: int = 20
    database_max_overflow: int = 10

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_password: Optional[str] = None

    # ZFS
    zfs_system_pool: str = "disruptor-system"
    zfs_media_pool: str = "disruptor-media"
    zfs_enable_compression: bool = True
    zfs_default_quota_gb: int = 100

    # Liquidsoap
    liquidsoap_binary: str = "/usr/bin/liquidsoap"
    liquidsoap_base_port: int = 1234
    liquidsoap_harbor_base_port: int = 8001
    # Per-station JSON configs are written here; station.liq (the shared
    # template) lives here too. Must match the disruptor-liquidsoap@ unit.
    liquidsoap_config_dir: str = "/opt/disruptor/liquidsoap"
    # Per-station control sockets (Unix, 0600): RuntimeDirectory of the unit.
    liquidsoap_runtime_dir: str = "/run/disruptor-liquidsoap"
    # systemd template unit that runs one Liquidsoap per station.
    liquidsoap_unit_template: str = "disruptor-liquidsoap@{station_id}.service"
    # Root oneshot that mounts one tenant dataset (Linux only lets root mount).
    zfs_mount_unit_template: str = "disruptor-zfs-mount@{slug}.service"

    # Icecast
    icecast_host: str = "localhost"
    icecast_port: int = 8000
    icecast_admin_user: str = "admin"
    icecast_admin_password: str
    icecast_source_password: str
    # Base URL listeners use (e.g. https://stream.example.com). Defaults to
    # http://<icecast_host>:<icecast_port>.
    icecast_public_url: Optional[str] = None
    # Hostname DJs connect their encoder to for live (harbor) input.
    harbor_public_host: Optional[str] = None

    # Authentication
    jwt_secret_key: str = Field(..., min_length=32)
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30
    jwt_refresh_token_expire_days: int = 7

    # Media
    media_base_path: str = "/disruptor-media/tenants"
    media_max_upload_size_mb: int = 100
    media_allowed_formats: str = "mp3,flac,aac,ogg,wav,m4a"

    @property
    def media_allowed_formats_list(self) -> List[str]:
        return [fmt.strip() for fmt in self.media_allowed_formats.split(",")]

    # Scheduler
    scheduler_clockwheel_interval_seconds: int = 60
    scheduler_playlist_refresh_seconds: int = 30

    # Logging
    log_level: str = "INFO"
    log_format: str = "json"
    log_file: str = "/disruptor-system/logs/disruptor.log"

    # CORS
    cors_origins: str = "http://localhost:3000,http://localhost:8080"
    cors_allow_credentials: bool = True

    @property
    def cors_origins_list(self) -> List[str]:
        # Empty means same-origin only (the UI is served by the same nginx).
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    # Analytics
    analytics_retention_days: int = 365
    analytics_aggregate_interval_minutes: int = 5

    # Backup
    backup_dir: str = "/var/backups/disruptor"
    backup_retention_days: int = 30
    snapshot_retention_daily: int = 7
    snapshot_retention_weekly: int = 4
    snapshot_retention_monthly: int = 6

    @validator("secret_key", "jwt_secret_key")
    def validate_secret_keys(cls, v):
        # Any shipped placeholder ("change-this-...", "CHANGE_THIS_...",
        # "CHANGE_ME") must be replaced, not just the two exact defaults.
        if v.lower().startswith("change"):
            raise ValueError("Secret keys must be changed from default values")
        return v

    @validator("cors_origins")
    def validate_cors_origins(cls, v, values):
        """Prevent localhost CORS origins in production"""
        app_env = values.get("app_env", "production")
        if app_env == "production":
            origins = [origin.strip() for origin in v.split(",")]
            for origin in origins:
                if "localhost" in origin.lower() or "127.0.0.1" in origin:
                    raise ValueError(
                        f"localhost/127.0.0.1 not allowed in CORS_ORIGINS for production. "
                        f"Found: {origin}"
                    )
                if origin.startswith("http://") and "example.com" not in origin:
                    import warnings

                    warnings.warn(
                        f"CORS origin '{origin}' uses HTTP instead of HTTPS. "
                        "Consider using HTTPS in production.",
                        UserWarning,
                    )
        return v


# Global settings instance
settings = Settings()
