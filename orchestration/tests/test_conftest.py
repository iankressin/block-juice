"""What conftest.py gives every test. Importing dbt.cli.main loads the nearest .env into the process, and so does bj's
main(); without the resets the warehouse settings they load reach every test, and the Postgres tests stop skipping and
use that server."""

import os
import subprocess
import sys
from pathlib import Path

from pipeline import cli

CONFTEST = Path(__file__).with_name("conftest.py")
IN_TEST = "BJ_TEST_ENV_IN_TEST"

# Three modules run under a copy of conftest.py in a pytest of their own, collected in this order. The first and the
# last each set a value when imported, as `import dbt.cli.main` does. The asserts read locals, so a failure never
# prints the whole environment and its secrets.
MODULES = {
    "test_a.py": """
import os
import pytest

os.environ["BJ_PROBE_FIRST"] = "set-by-the-first-module"


@pytest.fixture(scope="module")
def late():
    return os.environ.get("BJ_PROBE_LAST")


def test_a_module_fixture_sees_nothing_the_last_module_loaded(late):
    assert late is None
""",
    "test_b.py": """
import os

SEEN = os.environ.get("BJ_PROBE_FIRST")


def test_a_module_is_collected_without_what_an_earlier_one_loaded():
    assert SEEN is None
""",
    "test_c.py": """
import os

os.environ["BJ_PROBE_LAST"] = "set-by-the-last-module"


def test_nothing():
    pass
""",
}


def test_what_a_module_loads_while_pytest_collects_reaches_no_other_module_or_test(tmp_path):
    (tmp_path / "conftest.py").write_text(CONFTEST.read_text())
    for name, text in MODULES.items():
        (tmp_path / name).write_text(text)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True, timeout=120,
    )
    assert run.returncode == 0, run.stdout[-2000:]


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
