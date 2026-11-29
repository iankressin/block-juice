import os

import pytest

# The environment pytest started with, read when it loads this file, before any test module is imported. Importing
# dbt.cli.main loads the nearest .env into the process, and so does bj's main(), so the root .env's warehouse settings
# would otherwise reach every test, and the Postgres tests would stop skipping and use that server.
STARTING_ENVIRONMENT = os.environ.copy()


def reset_environment():
    # pytest sets PYTEST_CURRENT_TEST during each test and deletes it itself.
    for name in set(os.environ) - set(STARTING_ENVIRONMENT) - {"PYTEST_CURRENT_TEST"}:
        del os.environ[name]
    os.environ.update(STARTING_ENVIRONMENT)


def pytest_collectstart(collector):
    """Collects each module in the starting environment too, so a skipif read at import sees no .env an earlier
    module's import loaded."""
    reset_environment()


def pytest_collection_finish(session):
    """Resets once more after the last module's import, which may load a .env too. A module-scoped fixture sets up
    before the `environment` fixture of its first test, so this is the reset it sees."""
    reset_environment()


@pytest.fixture(autouse=True)
def environment():
    """Starts and ends each test with the environment pytest started with."""
    reset_environment()
    yield
    reset_environment()


@pytest.fixture(autouse=True)
def dagster_home(environment, tmp_path_factory, monkeypatch):
    """Keeps the runs tests make out of the checkout's own Dagster history, where bj puts them by default. It needs
    `environment` so its setting comes after the reset."""
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path_factory.mktemp("dagster_home")))
