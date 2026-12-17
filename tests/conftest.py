import pytest

from agent import config


@pytest.fixture(autouse=True)
def _boost_off_by_default():
    """The boost window (config.boost_on) reads the real budget file; tests start with it off and switch it on when they mean to."""
    config._boost_cache.update(at=1e18, v=False)
    yield
    config._boost_cache.update(at=0.0, v=False)
