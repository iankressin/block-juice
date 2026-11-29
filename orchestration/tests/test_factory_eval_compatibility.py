"""The build run's work-job steps, run as the workflow has them. Default-branch factory steps must also work with
a ticket branch's older bj command."""

import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml


REPO = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((REPO / ".github/workflows/factory-build.yml").read_text())
STEPS = WORKFLOW["jobs"]["work"]["steps"]

# The legacy CLI contract at 16e1e7e: answer --eval writes to the root answer directory;
# check has no --eval option and writes its verdict to that same answer.json. A separate
# executable ensures the workflow really probes and invokes the old parser/layout.
LEGACY_CLI = '''\
import argparse
import json
import os
import re
from pathlib import Path

root = argparse.ArgumentParser()
commands = root.add_subparsers(dest="command", required=True)
answer = commands.add_parser("answer")
answer.add_argument("slug")
answer.add_argument("--eval", action="store_true")
check = commands.add_parser("check")
check.add_argument("slug")
check.add_argument("name")
check.add_argument("status", choices=("passed", "failed"))
check.add_argument("detail", nargs="+")
args = root.parse_args()
folder = Path(os.environ["TEST_ROOT"]) / "answers" / args.slug
folder.mkdir(parents=True, exist_ok=True)
path = folder / "answer.json"
if args.command == "answer":
    path.write_text(json.dumps({"eval": args.eval, "checks": []}))
    (folder / "results").mkdir(exist_ok=True)
else:
    data = json.loads(path.read_text())
    data["checks"].append({"name": args.name, "status": args.status, "detail": " ".join(args.detail)})
    path.write_text(json.dumps(data))
'''


def command_environment(tmp_path, legacy):
    executable = tmp_path / "bj.py"
    current = """\
import os
import re
import sys
from pathlib import Path
from pipeline import cli
cli.REPO_ROOT = Path(os.environ["TEST_ROOT"])
sys.exit(cli.main(sys.argv[1:]))
"""
    executable.write_text(LEGACY_CLI if legacy else current)
    # Only replace uv's environment/bootstrap layer; run a real Python CLI parser and writer.
    uv = tmp_path / "uv"
    uv.write_text(
        "#!/bin/sh\nshift 4\nexec " + shlex.quote(sys.executable) + " "
        + shlex.quote(str(executable)) + ' "$@"\n'
    )
    uv.chmod(0o755)
    return {
        **os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TEST_ROOT": str(tmp_path),
        "PYTHONPATH": str(REPO / "orchestration"), "SLUG": "sample", "NAME": "sample",
        "STATUS": "passed", "DETAIL": "matches oracle", "FACTORY": str(REPO / ".github/factory"),
        "ISSUE": "12", "BRANCH": "factory/12-sample", "PR": "",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }


def run_script(script, env, tmp_path):
    return subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", script], env=env, cwd=tmp_path,
        capture_output=True, text=True, check=True,
    )


@pytest.mark.parametrize("legacy", [True, False], ids=["old-ticket-cli", "current-cli"])
def test_factory_detects_the_checked_out_cli_and_uses_its_eval_directory(tmp_path, legacy):
    env = command_environment(tmp_path, legacy)
    folder = tmp_path / "answers/sample"
    if legacy:
        run_script("uv run --project orchestration bj answer sample --eval", env, tmp_path)
        assert json.loads((folder / "answer.json").read_text())["eval"] is True
    else:
        folder.mkdir(parents=True)
        (folder / "answer.json").write_text('{"eval": false, "checks": []}')
        (folder / "eval").mkdir()
        (folder / "eval/answer.json").write_text('{"eval": true, "checks": []}')

    detect = next(step for step in STEPS if step.get("id") == "answer_layout")
    run_script(detect["run"], env, tmp_path)
    layout = dict(line.split("=", 1) for line in Path(env["GITHUB_OUTPUT"]).read_text().splitlines())
    expected = "answers/sample" if legacy else "answers/sample/eval"
    assert layout == {"answer_dir": expected}

    env.update(ANSWER_DIR=layout["answer_dir"])
    Path(env["GITHUB_OUTPUT"]).write_text("")
    prompt = next(step for step in STEPS if step.get("id") == "prompt")
    run_script(prompt["run"], env, tmp_path)
    rendered = Path(env["GITHUB_OUTPUT"]).read_text()
    assert f"Evaluation answer directory: `{expected}`" in rendered
    assert "<eval-dir>/answer.md" in rendered
    assert "answers/<slug>/eval/answer.md" not in rendered


# The build run's own steps, run as the workflow has them. uv runs python and a stand-in bj for real and skips
# dbt; gh returns the ticket's comments. `uv run --project <dir> <tool> args` drops its first three words.
FAKE_UV = """\
#!/bin/sh
shift 3
tool=$1
shift
case "$tool" in
  python) exec {python} "$@" ;;
  bj) exec {python} {bj} "$@" ;;
  dbt) exit 0 ;;
esac
echo "fake uv: no tool $tool" >&2
exit 1
"""
# bj answer --eval as it can end: a fresh answer whose reference_match passed, published as bj publishes it, or
# an error before any answer.
FAKE_BJ = """\
import json, os, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from pipeline.answer_artifacts import publish
if os.environ["FAKE_BJ"] == "error":
    print("bj: error: the analysis by_pool returns no column swaps", file=sys.stderr)
    sys.exit(2)
folder = Path("answers") / sys.argv[2] / "eval"
prepared = Path(tempfile.mkdtemp())
check = {"name": "reference_match", "status": "passed", "detail": "0 mismatches over tolerance"}
(prepared / "answer.json").write_text(json.dumps({"answered_at": datetime.now(timezone.utc).isoformat(), "checks": [check]}))
publish(folder, prepared)
"""
BOT = "blockjuice-factory[bot]"
SCOPE = """\
slug: sample
question: How many swaps did each pool have?
oracle: {kind: dune, ref: Dune query 1234567, independent_of_portal: true, covers: Every swap in the window.}
window: {chain: ethereum, from: 2026-10-15T00:00:00Z, to: 2026-10-16T00:00:00Z, blocks: [23580000, 23587000]}
tolerance: {kind: absolute, value: 0}
reference: {key: [pool], value: swaps}
full_window: {from: 2026-10-01T00:00:00Z, to: 2026-11-01T00:00:00Z, blocks: 222450, estimate_minutes: 40}
duplicates: []
"""
REFERENCE = "pool,swaps\n0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640,4127\n"
QUESTION = """\
question: How many swaps did each pool have?
analyses: [by_pool]
reference: {analysis: by_pool, key: [pool], value: swaps, tolerance: {kind: absolute, value: 0}, oracle: Dune query 1234567}
"""
EXPRESSION = re.compile(r"^\$\{\{ steps\.([a-z_]+)\.outputs\.([a-z_]+) \}\}$")


def run_step(step_id, env, outputs, tmp_path):
    """Runs a work-job step with its env resolved from the outputs of the steps before it, and records its own."""
    step = next(step for step in STEPS if step.get("id") == step_id)
    wired = {name: outputs[m[1]][m[2]] for name, value in (step.get("env") or {}).items() if (m := EXPRESSION.match(str(value)))}
    output = tmp_path / f"{step_id}.output"
    output.write_text("")
    run_script(step["run"], {**env, **wired, "GITHUB_OUTPUT": str(output)}, tmp_path)
    outputs[step_id] = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return outputs[step_id]


def build_run(tmp_path, bj):
    """The environment of a build run's work job up to the model step, with the scope comment read."""
    (tmp_path / "bj.py").write_text(FAKE_BJ)
    uv = tmp_path / "uv"
    uv.write_text(FAKE_UV.format(python=shlex.quote(sys.executable), bj=shlex.quote(str(tmp_path / "bj.py"))))
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\ncat "$FAKE_COMMENTS"\n')
    for fake in (uv, gh):
        fake.chmod(0o755)
    body = f"<!-- factory:scope -->\nThe scope.\n\n```yaml\n{SCOPE}```\n\n```csv\n{REFERENCE}```\n"
    comments = tmp_path / "comments.json"
    comments.write_text(json.dumps([[{"user": {"login": BOT, "type": "Bot"}, "body": body}]]))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"issue": {"number": 12, "title": "Sample", "body": "A question.", "user": {"login": "owner"}, "author_association": "OWNER"}}))
    (tmp_path / "runner").mkdir()
    (tmp_path / "transformation").mkdir()
    env = {
        **os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path / "runner"),
        "GH_REPO": "owner/repo", "ISSUE": "12", "BOT": BOT, "FAKE_COMMENTS": str(comments), "FAKE_BJ": bj,
        "PYTHONPATH": str(REPO / "orchestration"), "GITHUB_EVENT_PATH": str(event),
    }
    outputs = {"glue": {"dir": str(REPO / ".github/factory")}}
    run_step("scope", env, outputs, tmp_path)
    return env, outputs


def ship(tmp_path, question=QUESTION, reference=REFERENCE):
    folder = tmp_path / "answers/sample"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "question.yaml").write_text(question)
    (folder / "reference.csv").write_text(reference)


def test_the_verdict_of_a_reference_shipped_as_scoped_is_bjs(tmp_path):
    env, outputs = build_run(tmp_path, bj="pass")
    assert (tmp_path / ".factory/scope.yaml").read_text() == SCOPE
    assert (tmp_path / ".factory/reference.csv").read_text() == REFERENCE
    ship(tmp_path)
    verdict = run_step("verdict", env, outputs, tmp_path)
    assert (verdict["status"], verdict["kind"]) == ("passed", "passed")


def test_an_eval_run_that_ends_in_an_error_names_the_error_in_the_verdict(tmp_path):
    env, outputs = build_run(tmp_path, bj="error")
    ship(tmp_path)
    verdict = run_step("verdict", env, outputs, tmp_path)
    assert verdict == {
        "status": "failed", "kind": "not_run",
        "detail": "bj answer --eval wrote no answer.json: bj: error: the analysis by_pool returns no column swaps",
    }


def test_the_verdict_never_reads_an_eval_answer_the_model_left(tmp_path):
    env, outputs = build_run(tmp_path, bj="error")
    ship(tmp_path)
    left = tmp_path / "answers/sample/eval/answer.json"
    left.parent.mkdir(parents=True)
    # Dated ahead, so only the step's rm keeps it from passing as this run's answer.
    left.write_text(json.dumps({"answered_at": "2099-01-01T00:00:00Z",
                                "checks": [{"name": "reference_match", "status": "passed", "detail": "0 mismatches"}]}))
    verdict = run_step("verdict", env, outputs, tmp_path)
    assert (verdict["status"], verdict["kind"]) == ("failed", "not_run")
    assert not left.exists()


def test_the_verdict_keeps_the_narrative_the_model_wrote_for_the_eval_window(tmp_path):
    env, outputs = build_run(tmp_path, bj="pass")
    ship(tmp_path)
    eval_dir = tmp_path / "answers/sample/eval"
    eval_dir.mkdir(parents=True)
    (eval_dir / "answer.md").write_text("The model's narrative.\n")
    verdict = run_step("verdict", env, outputs, tmp_path)
    assert (verdict["status"], verdict["kind"]) == ("passed", "passed")
    assert (eval_dir / "previous/answer.md").exists()
    assert (eval_dir / "answer.md").read_text() == "The model's narrative.\n"


# The publish job's steps, run as the workflow has them on a runner the model never touched. Each `${{ a || b }}`
# takes the first of its terms that is set. gh logs each call and answers the few the steps make.
PUBLISH = WORKFLOW["jobs"]["publish"]["steps"]
CONTEXT = re.compile(r"^\$\{\{ (.+) \}\}$")
FAKE_GH = """\
#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$*" in
  *"/comments"*) cat "$FAKE_COMMENTS" ;;
  *"/compare/"*) echo 1 ;;
  "pr create"*) echo https://github.com/owner/repo/pull/7 ;;
  "pr view"*"url"*) echo https://github.com/owner/repo/pull/7 ;;
esac
"""
# uv as publish must call it: PyYAML pinned to orchestration's uv.lock, and no project, config or
# .python-version file from the checkout the patch wrote. It logs the call and runs the script here.
PYYAML = next(p["version"] for p in tomllib.loads((REPO / "orchestration/uv.lock").read_text())["package"] if p["name"] == "pyyaml")
PINNED = f"run --no-project --no-config --python {WORKFLOW['env']['PYTHON_VERSION']} --with pyyaml=={PYYAML} python -I "
FAKE_PUBLISH_UV = """\
#!/bin/sh
echo "$*" >> "$UV_LOG"
pwd >> "$UV_LOG.cwd"
case "$*" in
  "{pinned}"*) shift 9; exec {python} -I "$@" ;;
esac
echo "fake uv: not the pinned call: $*" >&2
exit 9
"""


def run_publish_step(step_id, env, context, tmp_path):
    step = next(step for step in PUBLISH if step.get("id") == step_id)

    def resolve(value):
        m = CONTEXT.match(str(value))
        terms = [term.strip() for term in m[1].split("||")] if m else []
        return next((context[term] for term in terms if context.get(term)), "") if m else str(value)

    output = tmp_path / f"publish-{step_id}.output"
    output.write_text("")
    wired = {name: resolve(value) for name, value in (step.get("env") or {}).items()}
    run_script(step["run"], {**env, **wired, "GITHUB_OUTPUT": str(output)}, tmp_path)
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def publish_run(tmp_path, work_verdict, comments=None):
    """A publish runner after the patch applied: the checkout holds what the model shipped."""
    gh = tmp_path / "bin/gh"
    gh.parent.mkdir()
    gh.write_text(FAKE_GH)
    uv = tmp_path / "bin/uv"
    uv.write_text(FAKE_PUBLISH_UV.format(pinned=PINNED, python=shlex.quote(sys.executable)))
    for fake in (gh, uv):
        fake.chmod(0o755)
    scope = f"<!-- factory:scope -->\nThe scope.\n\n```yaml\n{SCOPE}```\n\n```csv\n{REFERENCE}```\n"
    path = tmp_path / "publish-comments.json"
    path.write_text(json.dumps(comments if comments is not None else [[{"user": {"login": BOT, "type": "Bot"}, "body": scope}]]))
    (tmp_path / "publish-temp/out").mkdir(parents=True)
    (tmp_path / "publish-temp/out/model.txt").write_text("success\n")
    env = {
        **os.environ, "PATH": f"{gh.parent}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path / "publish-temp"),
        "GH_REPO": "owner/repo", "ISSUE": "12", "RUN_URL": "https://example.com/run", "BASE": "main",
        "BRANCH": "factory/12-sample", "SLUG": "sample", "FAKE_COMMENTS": str(path), "GH_LOG": str(tmp_path / "gh.log"),
        "UV_LOG": str(tmp_path / "uv.log"), "PYTHON_VERSION": WORKFLOW["env"]["PYTHON_VERSION"],
    }
    context = {"steps.app.outputs.token": "token", "needs.claim.outputs.bot": BOT,
               "steps.glue.outputs.dir": str(REPO / ".github/factory"),
               **{f"needs.work.outputs.{key}": value for key, value in work_verdict.items()},
               **{f"needs.work.outputs.{name}": "success" for name in ("typecheck", "package_tests", "dbt_parse", "pytest")}}
    return env, context


def test_publish_finds_a_reference_the_model_changed_whatever_the_work_job_said(tmp_path):
    env, outputs = build_run(tmp_path, bj="pass")
    widened = QUESTION.replace("value: 0}", "value: 5}")
    ship(tmp_path, widened, REFERENCE.replace(",4127", ",4100"))
    # The model can rewrite whatever the work job checks with, so its verdict there can say passed.
    (tmp_path / ".factory/scope.yaml").write_text(SCOPE.replace("value: 0}", "value: 5}"))
    (tmp_path / ".factory/reference.csv").write_text(REFERENCE.replace(",4127", ",4100"))
    work = {"status": "passed", "kind": "passed", "detail": "0 mismatches over tolerance"}
    env, context = publish_run(tmp_path, work)
    reference = run_publish_step("reference", env, context, tmp_path)
    assert (reference["status"], reference["kind"]) == ("failed", "mismatch")
    assert reference["detail"].startswith("answers/sample/reference.csv lacks 1 scope row(s), first 0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640,4127;")
    assert "answers/sample/question.yaml reference.tolerance is" in reference["detail"]

    context.update({f"steps.reference.outputs.{key}": value for key, value in reference.items()})
    run_publish_step("pr", env, context, tmp_path)
    calls = (tmp_path / "gh.log").read_text()
    assert "pr edit 7 --add-label reference-mismatch" in calls
    body = (tmp_path / "publish-temp/pr-body.md").read_text()
    assert f"| Reference check `reference_match` | failed: {reference['detail']} |" in body
    assert "Refs #12" in body and "Closes #12" not in body
    uv_calls = (tmp_path / "uv.log").read_text().splitlines()
    assert [call.split()[10] for call in uv_calls] == ["extract", "reference-check"]
    assert all(call.startswith(PINNED) for call in uv_calls)


def test_publish_runs_uv_where_no_file_of_the_model_can_steer_it(tmp_path):
    ship(tmp_path)
    # uv finds a .venv, a .python-version or a uv.toml in its folder or above it; the patch could add any.
    for planted in (".venv/bin/python", ".python-version", "uv.toml"):
        (tmp_path / planted).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / planted).write_text("planted\n")
    env, context = publish_run(tmp_path, {"status": "passed", "kind": "passed", "detail": "0 mismatches over tolerance"})
    assert run_publish_step("reference", env, context, tmp_path) == {}
    folders = {Path(line) for line in (tmp_path / "uv.log.cwd").read_text().splitlines()}
    assert len(folders) == 1
    folder = folders.pop().resolve()
    # On a runner $RUNNER_TEMP is outside the checkout; here it sits inside, so the folder must be one of its own.
    runner_temp = Path(env["RUNNER_TEMP"]).resolve()
    assert folder.is_relative_to(runner_temp) and folder != runner_temp
    assert sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()) == [
        "answers/sample/question.yaml", "answers/sample/reference.csv"]


def test_publish_sets_up_uv_without_a_cache():
    setup = next(step for step in PUBLISH if str(step.get("uses", "")).startswith("astral-sh/setup-uv@"))
    work_setup = next(step for step in STEPS if str(step.get("uses", "")).startswith("astral-sh/setup-uv@"))
    assert setup["uses"] == work_setup["uses"]
    assert setup["with"] == {"enable-cache": False}


def test_publish_keeps_the_work_verdict_when_the_reference_is_as_scoped(tmp_path):
    ship(tmp_path)
    work = {"status": "failed", "kind": "not_run", "detail": "coverage failed: evm-uniswap-v3 not loaded"}
    env, context = publish_run(tmp_path, work)
    assert run_publish_step("reference", env, context, tmp_path) == {}
    run_publish_step("pr", env, context, tmp_path)
    assert "pr edit 7 --add-label not-verified" in (tmp_path / "gh.log").read_text()
    assert "| Reference check `reference_match` | failed: coverage failed: evm-uniswap-v3 not loaded |" in (
        tmp_path / "publish-temp/pr-body.md").read_text()


def test_publish_fails_the_verdict_when_it_cannot_check_the_reference(tmp_path):
    ship(tmp_path)
    env, context = publish_run(tmp_path, {"status": "passed", "kind": "passed", "detail": "0 mismatches over tolerance"}, comments=[[]])
    assert run_publish_step("reference", env, context, tmp_path) == {
        "status": "failed", "kind": "not_run",
        "detail": f"the reference check could not run: factory.py extract: the ticket has no scope comment from {BOT}",
    }
