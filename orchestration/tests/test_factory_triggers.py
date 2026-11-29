"""Who can start a factory run: the repository owner, by adding a label. Anyone can file an issue, and the labels
an issue form applies count as the filer's."""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = [REPO / ".github/workflows/factory-scope.yml", REPO / ".github/workflows/factory-build.yml"]
CLAIM_IF = re.compile(r"github\.event\.label\.name == '([a-z-]+)' && github\.event\.sender\.login == github\.repository_owner")


def jobs(path):
    return yaml.safe_load(path.read_text())["jobs"]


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


def test_filing_the_analysis_form_starts_no_factory_run():
    starts = {CLAIM_IF.fullmatch(jobs(path)["claim"]["if"]).group(1) for path in WORKFLOWS}
    form = yaml.safe_load((REPO / ".github/ISSUE_TEMPLATE/analysis.yml").read_text())
    assert starts == {"scope", "ready-for-agent"}
    assert not set(form.get("labels", [])) & starts
