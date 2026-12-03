"""The core workflows' own step scripts, replayed as the runner runs them. A ticket's kind label picks what each
step does, so the replay runs each step on a ticket of each kind."""

import hashlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("factory", REPO / ".github" / "factory" / "factory.py")
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)

STEP_TIMEOUT_S = 60
BOT = "blockjuice-factory[bot]"
BASE = "f079c67a1b2c3d4e5f60718293a4b5c6d7e8f901"
PROOF_TEST = "ingestion/lib/src/sort.test.ts"
SCOPES = {
    "bug": f"""\
slug: sources-json-order
kind: bug
summary: generate-sources orders names by locale, and the check of its output by code point.
cause: ingestion/scripts/generate-sources-json.ts sorts with localeCompare.
proof:
  tests: [{PROOF_TEST}]
files: [ingestion/scripts/generate-sources-json.ts]
tests_may_change: []
open_questions: []
duplicates: []
""",
    "refactor": f"""\
slug: split-run-source
kind: refactor
summary: Split runSource into a reader and a writer.
stays: Every row runSource loads today, and the order it loads them in.
proof:
  tests: [{PROOF_TEST}]
files: [ingestion/lib/src/run/index.ts]
tests_may_change: []
contract_changes: []
open_questions: []
duplicates: []
""",
}
PROOF_PATCH = f"""\
diff --git a/{PROOF_TEST} b/{PROOF_TEST}
new file mode 100644
index 0000000..1111111
--- /dev/null
+++ b/{PROOF_TEST}
@@ -0,0 +1,3 @@
+import test from "node:test";
+
+test("orders names by code point", () => {{}});
"""
PATCHES = {"bug": PROOF_PATCH, "refactor": ""}

# gh as the steps call it. It logs each call to gh.log, and answers `gh issue view` with the file gh-labels and
# `gh api` with the file gh-comments.json, both in the step's folder.
FAKE_GH = """\
#!/bin/sh
echo "$*" >> {folder}/gh.log
case "$1 $2" in
  "issue view") cat {folder}/gh-labels ;;
  api*) cat {folder}/gh-comments.json ;;
esac
"""
# uv as the steps call the glue, `uv run --project orchestration python <args>`, and as proof-run runs a proof
# test file, `uv run --project orchestration pytest <file>`: this interpreter runs both.
FAKE_UV = """\
#!/bin/sh
case "$*" in
  "run --project orchestration python "*) shift 4; exec {python} "$@" ;;
  "run --project orchestration pytest "*) shift 4; exec {python} -m pytest -q -p no:cacheprovider "$@" ;;
esac
echo "fake uv: not a call the steps make: $*" >&2
exit 9
"""


def run_step(workflow, job, name, env, cwd):
    """Runs the step `name` of `job` in `workflow` from its own `run:`, as the runner does, in `cwd` with `env`.
    A fake gh in `cwd`/bin, first on PATH, answers from files and logs each call; a caller puts its other fakes
    there too. Returns the step's exit code, its outputs and what it printed."""
    steps = yaml.safe_load((REPO / ".github/workflows" / workflow).read_text())["jobs"][job]["steps"]
    script = next(step for step in steps if step.get("name") == name)["run"]
    fakes = cwd / "bin"
    fakes.mkdir(exist_ok=True)
    gh = fakes / "gh"
    gh.write_text(FAKE_GH.format(folder=shlex.quote(str(cwd))))
    gh.chmod(0o755)
    output = cwd / "github-output"
    output.write_text("")
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        env={**os.environ, **env, "PATH": f"{fakes}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)},
        cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=STEP_TIMEOUT_S,
    )
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return done.returncode, outputs, done.stdout


def claim_step(tmp_path, workflow, labels):
    """Runs "Claim the ticket" on ticket 12, which carries `labels`, and returns the step's outputs."""
    (tmp_path / "gh-labels").write_text("".join(f"{label}\n" for label in labels))
    code, outputs, printed = run_step(workflow, "claim", "Claim the ticket", {"ISSUE": "12", "GH_TOKEN": "token"}, tmp_path)
    assert code == 0, printed
    return outputs


def blob_id(text):
    """The id `git hash-object` gives a file that holds `text`."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def read_scope_step(tmp_path, comment_kind, ticket_kind):
    """Runs the build run's "Read the scope comment" on ticket 12, labelled `ticket_kind`, whose newest scope
    comment from the App is of `comment_kind`. Returns the step's outputs and exit code."""
    body = factory.core_scope_comment("The scope.\n", SCOPES[comment_kind], PATCHES[comment_kind], BASE, comment_kind)
    return work_reads_scope(tmp_path, body, ticket_kind)


def work_reads_scope(tmp_path, body, ticket_kind):
    """Runs the build run's "Read the scope comment" on ticket 12, labelled `ticket_kind`, whose newest scope
    comment from the App is `body`. Returns the step's outputs and exit code."""
    tmp_path.mkdir(exist_ok=True)
    comment = {"user": {"login": BOT, "type": "Bot"}, "author_association": "NONE", "created_at": "2026-11-30T10:00:00Z", "body": body}
    (tmp_path / "gh-comments.json").write_text(json.dumps([[comment]]))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"issue": {"number": 12, "title": "A ticket", "body": "The ticket.", "user": {"login": "owner"}, "author_association": "OWNER"}}))
    uv = tmp_path / "bin/uv"
    uv.parent.mkdir(exist_ok=True)
    uv.write_text(FAKE_UV.format(python=shlex.quote(sys.executable)))
    uv.chmod(0o755)
    (tmp_path / "runner").mkdir()
    env = {
        "RUNNER_TEMP": str(tmp_path / "runner"), "GITHUB_EVENT_PATH": str(event), "GH_REPO": "owner/repo", "ISSUE": "12",
        "GH_TOKEN": "token", "BOT": BOT, "FACTORY": str(REPO / ".github/factory"), "KIND": ticket_kind,
    }
    code, outputs, _ = run_step("factory-core-build.yml", "work", "Read the scope comment", env, tmp_path)
    return outputs, code


def post_scope_step(tmp_path, ticket_kind, red="passed", red_detail=""):
    """Runs the scope run's "Check the scope and post the comment" on ticket 12, labelled `ticket_kind`, with a
    refactor's valid scope folder and the proof's `red` status and detail on the base, as the work job reports
    them. The step runs the glue from the checkout, which here is a link to this repo's. Returns the step's exit
    code and the gh calls it made."""
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/factory").symlink_to(REPO / ".github/factory")
    (tmp_path / ".factory").mkdir()
    (tmp_path / ".factory/scope.yaml").write_text(SCOPES["refactor"])
    (tmp_path / ".factory/comment.md").write_text("The split moves no behaviour.\n")
    uv = tmp_path / "bin/uv"
    uv.parent.mkdir()
    uv.write_text(FAKE_UV.format(python=shlex.quote(sys.executable)))
    uv.chmod(0o755)
    (tmp_path / "runner").mkdir()
    env = {
        "RUNNER_TEMP": str(tmp_path / "runner"), "GITHUB_SHA": BASE, "ISSUE": "12", "GH_TOKEN": "token",
        "KIND": ticket_kind, "RED": red, "RED_DETAIL": red_detail,
    }
    code, _, _ = run_step("factory-core-scope.yml", "publish", "Check the scope and post the comment", env, tmp_path)
    log = tmp_path / "gh.log"
    return code, log.read_text() if log.exists() else ""


def put_proof_step(tmp_path, patch):
    """Runs "Put the scoped test on the branch" in a scratch repo, with `patch` as the scope's proof.patch.
    Returns the step's exit code and the last line it printed."""
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, timeout=STEP_TIMEOUT_S)
    (tmp_path / "runner/scope").mkdir(parents=True)
    (tmp_path / "runner/scope/proof.patch").write_text(patch)
    code, _, printed = run_step("factory-core-build.yml", "work", "Put the scoped test on the branch", {"RUNNER_TEMP": str(tmp_path / "runner")}, tmp_path)
    return code, (printed.splitlines() or [""])[-1]


# A refactor that moves one source file, held by one proof test that exists on the base.
SOURCE = "orchestration/pipeline/order.py"
MOVED = "orchestration/pipeline/names/order.py"
PROOF = "orchestration/tests/test_order.py"
REFACTOR_SCOPE = f"""\
slug: move-order
kind: refactor
summary: Move order.py into the names package.
stays: The order ordered() puts names in.
proof:
  tests: [{PROOF}]
files: [{SOURCE}, {MOVED}]
tests_may_change: []
contract_changes: []
open_questions: []
duplicates: []
"""
PROOF_TEXT = 'def test_names_sort_by_code_point():\n    assert sorted(["b", "B"]) == ["B", "b"]\n'
# What the model does on the work runner after the move.
REFACTOR_CHANGES = {
    "move the source file": lambda repo: None,
    "move the source file and edit the proof test": lambda repo: (repo / PROOF).write_text("def test_names_sort_by_code_point():\n    pass\n"),
    "move the source file and make it executable": lambda repo: (repo / MOVED).chmod(0o755),
}
# uv as publish and verify call the glue: no project, no config, and the PyYAML that orchestration's uv.lock
# pins. verify also runs bj install, which has nothing to install here, and the proof tests as FAKE_UV does.
# This interpreter runs the glue and the tests.
PUBLISH_PYTHON = yaml.safe_load((REPO / ".github/workflows/factory-core-build.yml").read_text())["env"]["PYTHON_VERSION"]
PYYAML = next(p["version"] for p in tomllib.loads((REPO / "orchestration/uv.lock").read_text())["package"] if p["name"] == "pyyaml")
FAKE_PINNED_UV = """\
#!/bin/sh
case "$*" in
  "run --no-project --no-config --python {version} --with pyyaml=={pyyaml} python -I "*) shift 9; exec {python} -I "$@" ;;
  "run --project orchestration bj install") exit 0 ;;
  "run --project orchestration pytest "*) shift 4; exec {python} -m pytest -q -p no:cacheprovider "$@" ;;
esac
echo "fake uv: not a call the steps make: $*" >&2
exit 9
"""
# What the work job may have built the run from, when it is not REFACTOR_SCOPE's comment: a refactor's scope
# comment with another slug or another proof test, or no scope_id at all.
NOT_THIS_SCOPE = {
    "another slug": REFACTOR_SCOPE.replace("slug: move-order", "slug: move-order-again"),
    "another proof test": REFACTOR_SCOPE.replace(f"tests: [{PROOF}]", "tests: [orchestration/tests/test_names.py]"),
    "an empty scope_id": None,
}


def work_scope_id(folder, prose, scope_yaml, base):
    """The scope_id the work job's "Read the scope comment" gives, run in `folder`, for a refactor's scope comment
    of `prose` and `scope_yaml` on `base`. "" when `scope_yaml` is None."""
    if scope_yaml is None:
        return ""
    outputs, code = work_reads_scope(folder, factory.core_scope_comment(prose, scope_yaml, "", base, "refactor"), "refactor")
    assert code == 0, outputs
    return outputs["scope_id"]


def replay_refactor(tmp_path, change, ticket_kind="refactor", built_from=REFACTOR_SCOPE):
    """Replays publish on a build run for a ticket labelled `ticket_kind`, where the model made `change`. A scratch repo, whose
    origin is its own path, holds the base: the source file and its passing proof test. The model's changes
    are cut into changes.patch with the work job's own commands, rename detection on, and the checkout goes
    back to the base. Then "Apply the model's changes" and "Check the shipped proof against the scope" run
    there, with gh serving a refactor's scope comment and the scope_id the work job gave for the comment of
    `built_from`. Returns the proof check's outputs, or `refused:` and what the apply step's `forbidden`
    output says when that step exits 1."""
    repo = tmp_path / "repo"
    git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True, capture_output=True, text=True, timeout=STEP_TIMEOUT_S).stdout
    (repo / SOURCE).parent.mkdir(parents=True)
    (repo / PROOF).parent.mkdir(parents=True)
    (repo / SOURCE).write_text("def ordered(names):\n    return sorted(names)\n")
    (repo / PROOF).write_text(PROOF_TEXT)
    git("init", "--quiet", ".")
    git("add", "-A")
    git("commit", "--quiet", "-m", "base")
    git("remote", "add", "origin", str(repo))
    base = git("rev-parse", "HEAD").strip()

    (repo / MOVED).parent.mkdir()
    (repo / SOURCE).rename(repo / MOVED)
    REFACTOR_CHANGES[change](repo)
    runner = tmp_path / "runner"
    (runner / "out").mkdir(parents=True)
    git("add", "-A")
    (runner / "out/changes.patch").write_text(git("diff", "--cached", "--binary"))
    git("reset", "--quiet", "--hard", base)

    prose = "The move keeps every name.\n"
    body = factory.core_scope_comment(prose, REFACTOR_SCOPE, "", base, "refactor")
    comment = {"user": {"login": BOT, "type": "Bot"}, "author_association": "NONE", "created_at": "2026-11-30T10:00:00Z", "body": body}
    (repo / "gh-comments.json").write_text(json.dumps([[comment]]))
    uv = repo / "bin/uv"
    uv.parent.mkdir()
    uv.write_text(FAKE_PINNED_UV.format(version=PUBLISH_PYTHON, pyyaml=PYYAML, python=shlex.quote(sys.executable)))
    uv.chmod(0o755)
    env = {
        "RUNNER_TEMP": str(runner), "GITHUB_SHA": base, "GITHUB_WORKSPACE": str(repo), "GH_REPO": "owner/repo", "ISSUE": "12",
        "PYTHON_VERSION": PUBLISH_PYTHON, "BRANCH": "factory/12-move-order", "BASE_SHA": base, "GLUE": str(REPO / ".github/factory"),
        "GH_TOKEN": "token", "BOT": BOT, "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-replay", "TICKET_KIND": ticket_kind,
        "SCOPE_ID": work_scope_id(tmp_path / "work", prose, built_from, base),
    }
    code, outputs, printed = run_step("factory-core-build.yml", "publish", "Apply the model's changes", env, repo)
    if code:
        return f"refused: {outputs.get('forbidden', printed)}"
    code, outputs, printed = run_step("factory-core-build.yml", "publish", "Check the shipped proof against the scope", env, repo)
    assert code == 0, printed
    return outputs


def write(repo, files):
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)


def scratch_repo(repo, files):
    """A git repo at `repo` whose one commit holds `files`. The replay's own files, the fakes and what the steps
    write beside them, are git-ignored, as .factory/ is in the real checkout, so a step's `git clean` keeps them.
    Returns a git runner and the commit."""
    repo.mkdir(parents=True)
    git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True, capture_output=True, text=True, timeout=STEP_TIMEOUT_S).stdout
    git("init", "--quiet", ".")
    (repo / ".git/info").mkdir(exist_ok=True)
    (repo / ".git/info/exclude").write_text("/.factory/\n/bin/\n/github-output\n/gh.log\n/gh-comments.json\n__pycache__/\n")
    write(repo, files)
    git("add", "-A")
    git("commit", "--quiet", "-m", "base")
    return git, git("rev-parse", "HEAD").strip()


# A proof test that runs the source file, so it ends by what the checkout's code does. proof-run runs it from
# the checkout's root.
RUNS_SOURCE = f'import runpy\n\n\ndef test_names_sort_by_code_point():\n    assert runpy.run_path("{SOURCE}")["ordered"](["b", "B"]) == ["B", "b"]\n'
BY_CODE_POINT = "def ordered(names):\n    return sorted(names)\n"
WITHOUT_CASE = "def ordered(names):\n    return sorted(names, key=str.lower)\n"
BUG_SCOPE = f"""\
slug: order-by-code-point
kind: bug
summary: ordered() sorts names without case.
cause: {SOURCE} sorts with key=str.lower.
proof:
  tests: [{PROOF}]
files: [{SOURCE}]
tests_may_change: []
open_questions: []
duplicates: []
"""
# By the ticket's kind: the scope, the base, and what the scope run's model leaves in the checkout. A bug's
# model writes the failing test and tries a fix. A refactor's breaks the code by hand to see its proof test
# fail, and edits that test. Each leaves a stray file too.
SCOPE_RUNS = {
    "bug": (BUG_SCOPE, {SOURCE: WITHOUT_CASE}, {PROOF: RUNS_SOURCE, SOURCE: BY_CODE_POINT}),
    "refactor": (REFACTOR_SCOPE, {SOURCE: BY_CODE_POINT, PROOF: RUNS_SOURCE}, {SOURCE: WITHOUT_CASE, PROOF: RUNS_SOURCE + "# tried\n"}),
}


def scope_work_steps(tmp_path, kind):
    """Replays the scope run's two work steps after the model, "Save the scoped test as a patch" and "Check the
    proof on the base", on a ticket of `kind` whose model left SCOPE_RUNS' changes behind. Returns the files the
    first step saved for publish, the second step's exit code and outputs, and git's status of the checkout."""
    scope, base_files, changes = SCOPE_RUNS[kind]
    repo, runner = tmp_path / "repo", tmp_path / "runner"
    git, base = scratch_repo(repo, base_files)
    runner.mkdir()
    (runner / "git-config").write_bytes((repo / ".git/config").read_bytes())
    write(repo, {**changes, "orchestration/pipeline/notes.py": "x = 1\n", ".factory/scope.yaml": scope, ".factory/comment.md": "The scope.\n"})
    uv = repo / "bin/uv"
    uv.parent.mkdir()
    uv.write_text(FAKE_UV.format(python=shlex.quote(sys.executable)))
    uv.chmod(0o755)
    env = {"RUNNER_TEMP": str(runner), "GITHUB_SHA": base, "GITHUB_WORKSPACE": str(repo), "FACTORY": str(REPO / ".github/factory"), "KIND": kind}
    code, _, printed = run_step("factory-core-scope.yml", "work", "Save the scoped test as a patch", env, repo)
    assert code == 0, printed
    saved = sorted(path.name for path in (runner / "out").iterdir())
    code, outputs, _ = run_step("factory-core-scope.yml", "work", "Check the proof on the base", env, repo)
    return saved, code, outputs, git("status", "--porcelain", "--untracked-files=all")


# What a refactor's build run makes of the source file: the same order, or another.
BUILDS = {
    "split the function": "def ordered(names):\n    return by_code_point(names)\n\n\ndef by_code_point(names):\n    return sorted(names)\n",
    "split the function and sort without case": "def ordered(names):\n    return by_code_point(names)\n\n\ndef by_code_point(names):\n    return sorted(names, key=str.lower)\n",
}


def verify_refactor(tmp_path, build, ticket_kind="refactor", built_from=REFACTOR_SCOPE):
    """Replays verify's "Run the proof" on a build run for a ticket labelled `ticket_kind`, whose model rewrote the source file as
    BUILDS[`build`]. A scratch repo, whose origin is its own path, holds the base: the source file and the proof
    test that runs it. The model's changes are cut into changes.patch as the work job cuts them, the ticket's
    comments hold a refactor's scope comment, and the step gets the scope_id the work job gave for the comment
    of `built_from`. Returns the step's outputs."""
    repo, runner = tmp_path / "repo", tmp_path / "runner"
    git, base = scratch_repo(repo, {SOURCE: BY_CODE_POINT, PROOF: RUNS_SOURCE})
    git("remote", "add", "origin", str(repo))
    write(repo, {SOURCE: BUILDS[build]})
    git("add", "-A")
    (runner / "out").mkdir(parents=True)
    (runner / "out/changes.patch").write_text(git("diff", "--cached", "--binary"))
    git("reset", "--quiet", "--hard", base)

    prose = "The split keeps the order.\n"
    body = factory.core_scope_comment(prose, REFACTOR_SCOPE, "", base, "refactor")
    comment = {"user": {"login": BOT, "type": "Bot"}, "author_association": "NONE", "created_at": "2026-11-30T10:00:00Z", "body": body}
    (runner / "comments.json").write_text(json.dumps([[comment]]))
    uv = repo / "bin/uv"
    uv.parent.mkdir()
    uv.write_text(FAKE_PINNED_UV.format(version=PUBLISH_PYTHON, pyyaml=PYYAML, python=shlex.quote(sys.executable)))
    uv.chmod(0o755)
    env = {
        "RUNNER_TEMP": str(runner), "GITHUB_SHA": base, "GITHUB_WORKSPACE": str(repo), "PYTHON_VERSION": PUBLISH_PYTHON,
        "BOT": BOT, "GLUE": str(REPO / ".github/factory"), "BASE_SHA": base, "TICKET_KIND": ticket_kind,
        "SCOPE_ID": work_scope_id(tmp_path / "work", prose, built_from, base),
    }
    code, outputs, printed = run_step("factory-core-build.yml", "verify", "Run the proof", env, repo)
    assert code == 0, printed
    return outputs


@pytest.mark.parametrize("workflow, label", [("factory-core-scope.yml", "scope"), ("factory-core-build.yml", "ready-for-agent")])
@pytest.mark.parametrize("kinds, outputs", [(["bug"], {"claimed": "true", "kind": "bug"}), (["refactor"], {"claimed": "true", "kind": "refactor"})])
def test_claim_hands_the_tickets_kind_to_the_run(tmp_path, workflow, label, kinds, outputs):
    assert claim_step(tmp_path, workflow, labels=[label, *kinds]) == outputs


@pytest.mark.parametrize("workflow, label", [("factory-core-scope.yml", "scope"), ("factory-core-build.yml", "ready-for-agent")])
@pytest.mark.parametrize("kinds, carries", [(["bug", "refactor"], "bug refactor"), ([], "none")])
def test_a_ticket_without_exactly_one_kind_label_is_handed_to_a_human(tmp_path, workflow, label, kinds, carries):
    assert claim_step(tmp_path, workflow, labels=[label, *kinds]) == {}
    calls = (tmp_path / "gh.log").read_text()
    assert f"issue edit 12 --remove-label {label}" in calls
    assert f"issue comment 12 --body This ticket must carry exactly one kind label, bug or refactor. It carries: {carries}. Fix the labels, then add `{label}` again." in calls
    assert "issue edit 12 --add-label ready-for-human" in calls


@pytest.mark.parametrize("kind", ["bug", "refactor"])
def test_a_build_run_reads_a_scope_comment_of_its_tickets_kind(tmp_path, kind):
    outputs, code = read_scope_step(tmp_path, comment_kind=kind, ticket_kind=kind)
    slug = yaml.safe_load(SCOPES[kind])["slug"]
    scope_id = f"{blob_id(SCOPES[kind])}-{blob_id(PATCHES[kind])}"
    assert (outputs, code) == ({"scoped": "true", "slug": slug, "branch": f"factory/12-{slug}", "scope_id": scope_id}, 0)
    assert (tmp_path / ".factory/proof.patch").read_text() == PATCHES[kind]


def test_a_build_run_refuses_a_scope_comment_of_another_kind(tmp_path):
    outputs, code = read_scope_step(tmp_path, comment_kind="bug", ticket_kind="refactor")
    assert (outputs, code) == ({"scoped": "kind"}, 1)


def test_a_scope_run_posts_no_scope_of_another_kind_than_the_tickets_label(tmp_path):
    code, calls = post_scope_step(tmp_path, ticket_kind="bug")
    assert (code, calls) == (1, "")
    # The hand-off quotes this file to the ticket.
    error = "factory.py core-comment: the scope is for a refactor ticket, but this ticket is labelled bug\n"
    assert (tmp_path / "runner/scope-check.txt").read_text() == error


def test_a_scope_run_posts_a_scope_of_the_tickets_kind(tmp_path):
    code, calls = post_scope_step(tmp_path, ticket_kind="refactor")
    assert (code, calls) == (0, f"issue comment 12 --body-file {tmp_path}/runner/scope-comment.md\n")


def test_a_scope_run_posts_no_scope_whose_proof_does_not_hold_on_the_base(tmp_path):
    detail = f"the proof tests must pass on the base, but {PROOF_TEST} failed"
    code, calls = post_scope_step(tmp_path, ticket_kind="refactor", red="failed", red_detail=detail)
    assert (code, calls) == (1, "")
    # The hand-off quotes this file to the ticket.
    assert (tmp_path / "runner/scope-check.txt").read_text() == f"The proof does not hold on the base yet: {detail}.\n"


def test_a_bugs_build_run_puts_its_test_on_the_branch(tmp_path):
    assert put_proof_step(tmp_path, patch=PROOF_PATCH) == (0, "")
    assert (tmp_path / PROOF_TEST).read_text().startswith('import test from "node:test";')


def test_a_refactors_build_run_puts_no_test_on_the_branch(tmp_path):
    # An empty proof.patch: git refuses to apply one, so the step must not try.
    assert put_proof_step(tmp_path, patch="") == (0, "the scope carries no test to put on the branch")


@pytest.mark.parametrize(
    ("change", "outputs"),
    [
        ("move the source file", {"guards": "none"}),
        ("move the source file and edit the proof test", {"guards": "none", "status": "failed", "kind": "mismatch", "detail": f"the branch changes tests the scope does not list: {PROOF}"}),
        ("move the source file and make it executable", "refused: a mode change"),
    ],
)
def test_publish_checks_a_refactor_that_moves_a_file(tmp_path, change, outputs):
    assert replay_refactor(tmp_path, change) == outputs


def test_publish_checks_no_proof_against_a_scope_comment_of_another_kind(tmp_path):
    # A refactor's scope comment on a ticket labelled bug: the bug's proof would go unchecked.
    detail = "the proof check could not run: the newest scope comment is for another kind of ticket than this ticket's label"
    assert replay_refactor(tmp_path, "move the source file", ticket_kind="bug") == {"status": "failed", "kind": "not_run", "detail": detail}


@pytest.mark.parametrize("built_from", NOT_THIS_SCOPE.values(), ids=list(NOT_THIS_SCOPE))
def test_publish_checks_no_proof_against_another_scope_comment_than_the_run_was_built_from(tmp_path, built_from):
    # A refactor's scope carries no patch to compare, so the id alone holds the check to the scope the run was built from.
    detail = "the proof check could not run: the newest scope comment is not the one this run was built from"
    assert replay_refactor(tmp_path, "move the source file", built_from=built_from) == {"status": "failed", "kind": "not_run", "detail": detail}


@pytest.mark.parametrize(
    ("kind", "saved", "outputs", "status"),
    [
        ("bug", ["comment.md", "proof.patch", "scope.yaml"], {"status": "passed", "kind": "passed", "detail": "1 scoped test file(s) fail on the base"}, f"?? {PROOF}\n"),
        ("refactor", ["comment.md", "scope.yaml"], {"status": "passed", "kind": "passed", "detail": "1 proof test file(s) pass on the base"}, ""),
    ],
)
def test_the_scope_run_checks_the_proof_on_the_base_with_only_a_bugs_test_on_it(tmp_path, kind, saved, outputs, status):
    # A refactor's proof tests exist already, so its scope run saves no patch and runs them on the base as it is.
    assert scope_work_steps(tmp_path, kind) == (saved, 0, outputs, status)


@pytest.mark.parametrize(
    ("build", "outputs"),
    [
        ("split the function", {"status": "passed", "kind": "passed", "detail": "1 proof test file(s) pass on the base and on the branch"}),
        ("split the function and sort without case", {"status": "failed", "kind": "mismatch", "detail": f"the proof tests must pass on the branch, but {PROOF} failed"}),
    ],
)
def test_verify_runs_a_refactors_proof_tests_on_the_base_as_it_is_and_on_the_branch(tmp_path, build, outputs):
    assert verify_refactor(tmp_path, build) == outputs


def test_verify_runs_no_proof_from_a_scope_comment_of_another_kind(tmp_path):
    detail = "the newest scope comment is for another kind of ticket than this ticket's label"
    assert verify_refactor(tmp_path, "split the function", ticket_kind="bug") == {"status": "failed", "kind": "not_run", "detail": detail}


@pytest.mark.parametrize("built_from", NOT_THIS_SCOPE.values(), ids=list(NOT_THIS_SCOPE))
def test_verify_runs_no_proof_from_another_scope_comment_than_the_run_was_built_from(tmp_path, built_from):
    detail = "the newest scope comment is not the one this run was built from"
    assert verify_refactor(tmp_path, "split the function", built_from=built_from) == {"status": "failed", "kind": "not_run", "detail": detail}


@pytest.mark.parametrize(("ticket_kind", "subject"), [("bug", "factory: fix #12 move-order"), ("refactor", "factory: refactor #12 move-order")])
def test_publish_names_the_tickets_kind_in_the_commit_subject(tmp_path, ticket_kind, subject):
    repo, origin = tmp_path / "repo", tmp_path / "origin.git"
    git, _ = scratch_repo(repo, {SOURCE: BY_CODE_POINT})
    git("clone", "--quiet", "--bare", ".", str(origin))
    git("remote", "add", "origin", str(origin))
    git("checkout", "--quiet", "-B", "factory/12-move-order")
    write(repo, {SOURCE: BUILDS["split the function"]})
    git("add", "-A")
    # gh answers `gh api /users/<bot> --jq .id` from this file.
    (repo / "gh-comments.json").write_text("4242\n")
    (tmp_path / "runner").mkdir()
    env = {
        "RUNNER_TEMP": str(tmp_path / "runner"), "GH_TOKEN": "token", "BOT": BOT, "TICKET_KIND": ticket_kind, "ISSUE": "12",
        "SLUG": "move-order", "BRANCH": "factory/12-move-order",
    }
    code, _, printed = run_step("factory-core-build.yml", "publish", "Commit and push", env, repo)
    assert code == 0, printed
    assert git("--git-dir", str(origin), "log", "-1", "--format=%s", "factory/12-move-order") == f"{subject}\n"


def test_a_build_run_stopped_by_a_scope_of_another_kind_tells_the_ticket_to_scope_again(tmp_path):
    run = "https://github.com/owner/repo/actions/runs/1"
    env = {"RUNNER_TEMP": str(tmp_path / "runner"), "GH_TOKEN": "token", "ISSUE": "12", "SCOPED": "kind", "RUN_URL": run}
    code, _, printed = run_step("factory-core-build.yml", "publish", "Hand the ticket to a human", env, tmp_path)
    assert code == 0, printed
    assert (tmp_path / "gh.log").read_text() == (
        f"issue comment 12 --body The newest scope comment is for another kind of ticket than this ticket's label. Add `scope` again. See run {run}.\n"
        "issue edit 12 --add-label ready-for-human\n"
    )
