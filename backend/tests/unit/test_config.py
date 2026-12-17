"""
Configuration Tests
"""

import pytest
from app.config import settings


@pytest.mark.unit
class TestConfig:
    """Test application configuration"""

    def test_app_settings_loaded(self):
        """Test that app settings are loaded"""
        assert settings.app_name is not None
        assert settings.app_env in ["development", "testing", "production"]

    def test_database_url_configured(self):
        """Test database URL is configured"""
        assert settings.database_url is not None
        assert "postgresql" in settings.database_url

    def test_jwt_configuration(self):
        """Test JWT configuration"""
        assert settings.jwt_secret_key is not None
        assert len(settings.jwt_secret_key) >= 32
        assert settings.jwt_algorithm == "HS256"
        assert settings.jwt_access_token_expire_minutes > 0

    def test_cors_origins(self):
        """Test CORS origins configuration"""
        origins = settings.cors_origins_list
        assert isinstance(origins, list)

    def test_media_configuration(self):
        """Test media upload configuration"""
        assert settings.media_max_upload_size_mb > 0
        formats = settings.media_allowed_formats_list
        assert isinstance(formats, list)
        assert len(formats) > 0
