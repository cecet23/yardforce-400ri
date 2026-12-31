import pytest


@pytest.fixture
def expected_lingering_timers():
    """Time-based automations keep their next trigger scheduled when a test ends."""
    return True
