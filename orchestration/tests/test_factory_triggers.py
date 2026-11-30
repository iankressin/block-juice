"""Who can start a factory run: the repository owner, by adding a label. Anyone can file an issue, and the labels
an issue form applies count as the filer's. Which run a label starts: the ticket's kind label, `bug` or `refactor`,
decides, so one label starts one run."""

import importlib.util
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("factory", REPO / ".github" / "factory" / "factory.py")
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)
WORKFLOWS = [
    REPO / ".github/workflows/factory-scope.yml",
    REPO / ".github/workflows/factory-build.yml",
    REPO / ".github/workflows/factory-core-scope.yml",
    REPO / ".github/workflows/factory-core-build.yml",
]
FORMS = [REPO / ".github/ISSUE_TEMPLATE" / name for name in ("analysis.yml", "bug.yml", "refactor.yml")]
CLAIM_IF = re.compile(
    r"github\.event\.label\.name == '([a-z-]+)' && github\.event\.sender\.login == github\.repository_owner"
    r" && (!?)\(contains\(github\.event\.issue\.labels\.\*\.name, 'bug'\)"
    r" \|\| contains\(github\.event\.issue\.labels\.\*\.name, 'refactor'\)\)"
)


def jobs(path):
    return yaml.safe_load(path.read_text())["jobs"]


def claim(path):
    """The label that starts the workflow, and whether it takes a core ticket, one with a kind label, or an
    analysis ticket, one without."""
    label, negated = CLAIM_IF.fullmatch(jobs(path)["claim"]["if"]).groups()
    return label, "analysis" if negated else "core"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_only_the_repository_owners_label_starts_a_factory_run(path):
    workflow = jobs(path)
    assert CLAIM_IF.fullmatch(workflow["claim"]["if"]), workflow["claim"]["if"]
    for name, job in workflow.items():
        if name == "claim":
            continue
        needs = job.get("needs", [])
        assert "claim" in (needs if isinstance(needs, list) else [needs]), f"{name} runs without claim"
        assert "needs.claim.outputs.claimed == 'true'" in job.get("if", ""), f"{name} runs when claim did not claim"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_the_model_reads_the_ticket_as_it_was_when_the_owner_added_the_label(path):
    scripts = "\n".join(step.get("run", "") for step in jobs(path)["work"]["steps"])
    assert 'jq .issue "$GITHUB_EVENT_PATH" > "$raw/issue.json"' in scripts
    assert 'issues/$ISSUE" >' not in scripts, "work fetches the issue again, so an edit after the label reaches the model"


def test_one_label_starts_one_run_on_a_ticket_of_any_kind():
    starts = Counter(claim(path) for path in WORKFLOWS)
    assert starts == {(label, side): 1 for label in ("scope", "ready-for-agent") for side in ("analysis", "core")}


def test_the_workflows_route_every_kind_the_glue_knows():
    for path in WORKFLOWS:
        routed = set(re.findall(r"contains\(github\.event\.issue\.labels\.\*\.name, '([a-z]+)'\)", jobs(path)["claim"]["if"]))
        assert routed == set(factory.KINDS), path.name


@pytest.mark.parametrize("path", FORMS, ids=lambda path: path.name)
def test_filing_a_form_starts_no_factory_run(path):
    starts = {claim(workflow)[0] for workflow in WORKFLOWS}
    assert starts == {"scope", "ready-for-agent"}
    assert not set(yaml.safe_load(path.read_text()).get("labels", [])) & starts


def test_the_bug_form_sends_its_ticket_to_the_core_runs_and_the_analysis_form_does_not():
    labels = {path.name: set(yaml.safe_load(path.read_text())["labels"]) for path in FORMS}
    assert "bug" in labels["bug.yml"]
    assert "bug" not in labels["analysis.yml"]


def test_each_kind_has_a_form_that_sets_its_label_and_a_prompt_for_each_run():
    for kind in factory.KINDS:
        form = yaml.safe_load((REPO / ".github/ISSUE_TEMPLATE" / f"{kind}.yml").read_text())
        assert set(form["labels"]) == {"needs-triage", kind}
        for run in ("scope", "build"):
            assert (REPO / ".github/factory" / f"{kind}-{run}.md").is_file(), f"{kind}-{run}.md"


BUILDS = [path for path in WORKFLOWS if path.name.endswith("build.yml")]


@pytest.mark.parametrize("path", BUILDS, ids=lambda path: path.name)
def test_a_build_run_takes_only_this_repos_own_pr_for_the_branch(path):
    """A pull request from a fork can carry the ticket branch's name, so a lookup by name alone could find it."""
    scripts = "\n".join(step.get("run", "") for job in jobs(path).values() for step in job["steps"])
    lookups = re.findall(r"gh pr list [^\n]*", scripts)
    assert len(lookups) == 2, lookups
    assert all("select(.isCrossRepository | not)" in lookup for lookup in lookups), lookups
    assert all('--base "$BASE"' in lookup for lookup in lookups), "a PR into another branch could be taken for the ticket's"
    assert not re.search(r'gh pr (view|edit|ready|merge|close) "\$BRANCH"', scripts), "a PR is named by its branch, not its number"


def test_a_bug_ticket_passes_only_when_publishs_own_check_ran_to_its_end():
    """verify runs the code under test, so its pass counts only beside a finished check in publish."""
    steps = {step.get("name"): step for step in jobs(REPO / ".github/workflows/factory-core-build.yml")["publish"]["steps"]}
    ran = "steps.proofcheck.outputs.guards"
    pr = steps["Open or update the draft PR"]
    assert pr["env"]["STATUS"] == "${{ steps.proofcheck.outputs.status || (" + ran + " && needs.verify.outputs.status) || 'failed' }}"
    assert re.search(r'if \[ "\$STATUS" != passed \]; then\s+STATUS=failed', pr["run"])
    assert 'if [ "$KIND" = passed ]; then KIND=not_run; fi' in pr["run"]
    # The ticket hears what the PR step settled on, never a verdict of its own making.
    assert steps["Report on the ticket"]["env"]["STATUS"] == "${{ steps.pr.outputs.status }}"


def test_a_bug_tickets_proof_is_of_the_commit_the_run_pushed():
    steps = {step.get("name"): step for step in jobs(REPO / ".github/workflows/factory-core-build.yml")["publish"]["steps"]}
    assert 'echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"' in steps["Commit and push"]["run"]
    pr = steps["Open or update the draft PR"]
    assert pr["env"]["PUSHED"] == "${{ steps.push.outputs.sha }}"
    assert 'if [ "$head" != "$PUSHED" ]; then' in pr["run"]


def test_a_patch_that_holds_the_secret_stays_out_of_the_artifact_and_stops_the_push():
    workflow = jobs(REPO / ".github/workflows/factory-core-build.yml")
    assert workflow["work"]["outputs"]["leaked"] == "${{ steps.transcript.outputs.leaked }}"
    collect = next(step for step in workflow["work"]["steps"] if step.get("id") == "transcript")["run"]
    # The search reads the files too: a binary file's bytes do not show in a patch's text.
    listed = collect.index("git diff --cached -z --name-only --no-renames --diff-filter=AM")
    searched = collect.index('python3 -I "$FACTORY/factory.py" leaks "$RUNNER_TEMP/leak-list" CLAUDE_CODE_OAUTH_TOKEN')
    assert listed < searched < collect.index('rm -f "$RUNNER_TEMP/out/changes.patch"') < collect.index('echo "leaked=true"')
    assert searched < collect.index('scrub "$RUNNER_TEMP/out"'), "the mask runs first and hides what the search looks for"
    assert "needs.work.outputs.leaked != 'true'" in workflow["verify"]["if"]
    mask = next(step for step in workflow["publish"]["steps"] if step.get("name") == "Mask secrets in the PR body")
    assert mask["env"]["WORK_LEAKED"] == "${{ needs.work.outputs.leaked }}"
    assert 'if [ "$WORK_LEAKED" = true ]; then' in mask["run"]
    assert "guards=" in (REPO / ".github/factory/factory.py").read_text()


def test_a_bug_or_refactor_patch_may_move_a_file():
    steps = jobs(REPO / ".github/workflows/factory-core-build.yml")["publish"]["steps"]
    apply = next(step for step in steps if step.get("name") == "Apply the model's changes")["run"]
    assert 'git diff --cached --summary --no-renames > "$RUNNER_TEMP/staged-summary"' in apply
