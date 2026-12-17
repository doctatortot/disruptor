"""
Security Utilities Unit Tests
"""

import pytest
from datetime import timedelta

from app.core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    decode_token,
)


@pytest.mark.unit
class TestSecurity:
    """Test security utilities"""

    def test_password_hashing(self):
        """Test password hashing and verification"""
        password = "testpassword123"
        hashed = get_password_hash(password)

        # Hash should be different from plain password
        assert hashed != password

        # Should verify correctly
        assert verify_password(password, hashed) is True

        # Should not verify with wrong password
        assert verify_password("wrongpassword", hashed) is False

    def test_jwt_token_creation_and_decoding(self):
        """Test JWT token creation and decoding"""
        user_id = 42
        token = create_access_token(data={"sub": str(user_id)})

        # Token should be a string
        assert isinstance(token, str)

        # Should decode correctly
        payload = decode_token(token)
        assert payload is not None
        assert payload["sub"] == str(user_id)

    def test_jwt_token_with_expiration(self):
        """Test JWT token with custom expiration"""
        user_id = 123
        expires_delta = timedelta(minutes=30)

        token = create_access_token(
            data={"sub": str(user_id)}, expires_delta=expires_delta
        )

        payload = decode_token(token)
        assert payload is not None
        assert payload["sub"] == str(user_id)
        assert "exp" in payload

    def test_invalid_jwt_token(self):
        """Test decoding invalid JWT token"""
        invalid_token = "invalid.jwt.token"

        payload = decode_token(invalid_token)
        assert payload is None
