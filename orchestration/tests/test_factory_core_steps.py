"""The core workflows' own step scripts, replayed as the runner runs them. A ticket's kind label picks what each
step does, so the replay runs each step on a ticket of each kind."""

import importlib.util
import json
import os
import shlex
import subprocess
import sys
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
# uv as the steps call the glue, `uv run --project orchestration python <args>`: this interpreter runs it.
FAKE_UV = """\
#!/bin/sh
if [ "$1 $2 $3 $4" != "run --project orchestration python" ]; then
  echo "fake uv: not a call of the glue: $*" >&2
  exit 9
fi
shift 4
exec {python} "$@"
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


def read_scope_step(tmp_path, comment_kind, ticket_kind):
    """Runs the build run's "Read the scope comment" on ticket 12, labelled `ticket_kind`, whose newest scope
    comment from the App is of `comment_kind`. Returns the step's outputs and exit code."""
    body = factory.core_scope_comment("The scope.\n", SCOPES[comment_kind], PATCHES[comment_kind], BASE, comment_kind)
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


def post_scope_step(tmp_path, ticket_kind):
    """Runs the scope run's "Check the scope and post the comment" on ticket 12, labelled `ticket_kind`, with a
    refactor's valid scope folder and a proof that held on the base. The step runs the glue from the checkout,
    which here is a link to this repo's. Returns the step's exit code and the gh calls it made."""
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
        "KIND": ticket_kind, "RED": "passed", "RED_DETAIL": "",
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


@pytest.mark.parametrize("workflow, label", [("factory-core-scope.yml", "scope"), ("factory-core-build.yml", "ready-for-agent")])
@pytest.mark.parametrize("kinds, outputs", [(["bug"], {"claimed": "true", "kind": "bug"}), (["refactor"], {"claimed": "true", "kind": "refactor"})])
def test_claim_hands_the_tickets_kind_to_the_run(tmp_path, workflow, label, kinds, outputs):
    assert claim_step(tmp_path, workflow, labels=[label, *kinds]) == outputs


@pytest.mark.parametrize("workflow, label", [("factory-core-scope.yml", "scope"), ("factory-core-build.yml", "ready-for-agent")])
def test_a_ticket_with_two_kind_labels_is_handed_to_a_human(tmp_path, workflow, label):
    assert claim_step(tmp_path, workflow, labels=[label, "bug", "refactor"]) == {}
    calls = (tmp_path / "gh.log").read_text()
    assert f"issue edit 12 --remove-label {label}" in calls
    assert "issue comment 12 --body This ticket must carry exactly one kind label" in calls
    assert f"Fix the labels, then add `{label}` again." in calls
    assert "issue edit 12 --add-label ready-for-human" in calls


@pytest.mark.parametrize("kind", ["bug", "refactor"])
def test_a_build_run_reads_a_scope_comment_of_its_tickets_kind(tmp_path, kind):
    outputs, code = read_scope_step(tmp_path, comment_kind=kind, ticket_kind=kind)
    slug = yaml.safe_load(SCOPES[kind])["slug"]
    assert (outputs, code) == ({"scoped": "true", "slug": slug, "branch": f"factory/12-{slug}"}, 0)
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


def test_a_bugs_build_run_puts_its_test_on_the_branch(tmp_path):
    assert put_proof_step(tmp_path, patch=PROOF_PATCH) == (0, "")
    assert (tmp_path / PROOF_TEST).read_text().startswith('import test from "node:test";')


def test_a_refactors_build_run_puts_no_test_on_the_branch(tmp_path):
    # An empty proof.patch: git refuses to apply one, so the step must not try.
    assert put_proof_step(tmp_path, patch="") == (0, "the scope carries no test to put on the branch")
