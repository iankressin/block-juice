"""What conftest.py gives every test. Importing dbt.cli.main loads the nearest .env into the process, and so does bj's
main(); without the environment fixture the warehouse settings they load reach every test, and the Postgres tests stop
skipping and use that server."""

import os

from pipeline import cli

AT_IMPORT = "BJ_TEST_ENV_AT_IMPORT"
IN_TEST = "BJ_TEST_ENV_IN_TEST"

# What `import dbt.cli.main` does to the process while pytest collects the tests.
os.environ[AT_IMPORT] = "loaded-while-collecting"


def test_no_test_sees_what_a_module_loaded_while_pytest_collected():
    # Values read into locals, so a failure never prints the whole environment and its secrets.
    value = os.environ.get(AT_IMPORT)
    assert value is None


def test_a_bj_command_loads_the_root_env_into_the_test_process(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(f"{IN_TEST}=from-root-env\n")
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    cli.main(["questions"])
    value = os.environ.get(IN_TEST)
    assert value == "from-root-env"


def test_the_next_test_does_not_see_what_the_last_one_loaded():
    # pytest runs a file's tests in order, so this one follows the test above.
    value = os.environ.get(IN_TEST)
    assert value is None
