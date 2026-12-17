"""
Dummy test to verify CI pipeline works.
"""

import pytest


@pytest.mark.unit
class TestDummy:
    """Dummy test that always passes"""

    def test_true_is_true(self):
        """Basic sanity check"""
        assert True

    def test_math_works(self):
        """Verify basic math"""
        assert 1 + 1 == 2
