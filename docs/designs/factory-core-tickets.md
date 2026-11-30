# Core tickets in the factory

*   **Author:** iankressin
*   **Status:** Bug and refactor tickets built (`docs/adr/0002-core-tickets.md`). Enhancement proposed.
*   **Date:** 2026-11-29

--------------------------------------------------------------------------------

## Overview

The factory turns analysis tickets into pipeline PRs (`docs/adr/0001-software-factory.md`). This design lets it take three more kinds of ticket: a bug, an enhancement and a refactor. These change the core of the repo: `ingestion/lib`, the `bj` CLI, the Dagster code, the dbt macros, the skill and the docs.

It is the same factory with two new tasks, a scope run and a build run for core tickets. Every service keeps the product ADR 0001 gave it, and the human does the same things: read the ticket and add `scope`, read the scope comment, add `ready-for-agent`, review the draft PR, merge.

Bug and refactor tickets are built. `docs/agents/factory.md` is their contract. The rest of this page is the plan for the enhancement, and the order to build the rest in.

## The problem

A build run must not grade its own work. An analysis ticket solves this with a reference from an oracle. Core code has no oracle, so nothing says what a right change looks like until a human reads the diff.

## The proof

The scope run sets what the build run must match. That is the **proof**. It rests on two checks, and a machine runs both:

1.  **New tests fail on the base.** For a bug or an enhancement, take the commit where the branch left the default branch, add only the tests in question, and run them. Each must fail. A test that passes before the change proves nothing about it. A refactor adds no test: its proof tests exist on the base, and each must pass there and on the branch.
2.  **The base's tests pass on the branch's code.** The build run may change no test file, shared test helper or test settings file the base holds, and may add no test settings file, apart from those the scope comment lists. With none changed, CI's TypeScript and Python tests on the PR are the base's tests on the branch's code. So a build run cannot pass by weakening an old test.

| Check | Bug (built) | Enhancement | Refactor (built) |
|---|---|---|---|
| New tests fail on the base | the test the scope run wrote, shipped byte for byte | the tests the build run wrote, one per "done when" line | no new test is needed |
| No old test changes | apart from tests the scope comment lists | apart from tests the scope comment lists | apart from tests the scope comment lists |

The first check runs in a `verify` job, on a runner the model never touched. It can, because it needs only the patch and a Postgres. The second is a comparison of file lists, which `publish` makes as data.

A proof test is a TypeScript test under `ingestion/` or a pytest file in `orchestration/tests/`. A changed dbt model relies on CI's `dbt build` and on planted bugs (`docs/planted-bugs.md`).

## Services

| Slot | Product |
|---|---|
| Ticket tracker | GitHub Issues, with a Bug and a Refactor form beside the Analysis form. A Feature form comes with its kind |
| Ticket source | The forms, filled by a human. The scope run lists near-duplicate tickets |
| Git host | GitHub, as the factory's GitHub App |
| Orchestrator | GitHub Actions on `issues: labeled`, one queue per ticket, never cancelled |
| Runner | GitHub-hosted runners with CI's Postgres service. The model step holds the model's credential and no chain or oracle secret |
| Observability platform | None. Each run uploads its transcript |

## Labels and routing

Each form applies `needs-triage` and one kind label: `bug` or `refactor`, and later `enhancement`. Filing a form starts nothing. Only the repository owner's `scope` and `ready-for-agent` start a run.

A ticket with a kind label goes to the core tasks. A ticket without one is an analysis ticket. So one label starts exactly one run. Each workflow's `claim` job reads the kind from the label event, and `orchestration/tests/test_factory_triggers.py` holds the workflows to that rule. Until a kind is built, its label routes nowhere new: today `bug` and `refactor` do.

`ready-for-agent` and `ready-for-human` keep their meaning. Two labels go on the PR when the proof does not pass:

| Label | Meaning |
|---|---|
| `proof-failed` | the proof ran and a check failed: a test does not pass on the branch, a shipped proof file differs from the scope, or the branch changes a test the scope does not list |
| `not-verified` | no valid proof ran: a new test passed on the base, a patch no longer applies, or a check could not run |

## The three workflows

Each is the same two tasks. The kind changes what the scope comment holds and what the verdict checks.

### Bug (built)

1.  A human files the Bug form: what happened, what should happen, and how to see it. The owner adds `scope`.
2.  The scope run reproduces the bug. It writes one test that fails because of the bug, in a place CI runs, and names the cause. It changes nothing but the test files.
3.  The workflow cuts those files into a patch, runs them on the base with the patch alone, and posts the scope comment when each fails: prose, a `yaml` block and the test as a `diff` block. When the run cannot reproduce the bug, the comment says what it tried and the ticket gets `ready-for-human`.
4.  The human checks that the test states the bug. They edit the ticket and add `scope` again, or add `ready-for-agent`.
5.  The build run puts the scoped test on the branch and fixes the code. It may add tests in other files. It never edits a file the scoped test is in: a test it cannot pass unchanged is a finding, and the run stops for a human.
6.  The verdict passes when the scoped test fails on the base and passes on the branch, each proof file ships byte for byte, and no existing test changed outside the scope's list.

### Enhancement (proposed)

1.  A human files the Feature form: why, what, the "done when" lines and what is out of scope. The form requires at least one "done when" line.
2.  The scope run reads the code the feature touches and the README contracts of those folders. It maps each "done when" line to a named test: file, name and the claim in one line.
3.  It writes the new and changed signatures as code and typechecks them on the runner. It lists the README contract lines that change, the files it expects to change, and each open question with a recommendation. It estimates the size, and proposes a split when one build run cannot hold it.
4.  The human answers the open questions by editing the ticket and adding `scope` again, until the scope comment lists none. Then they add `ready-for-agent`.
5.  The build run stops at once when the scope comment still lists an open question. Otherwise it writes each named test, sees it fail, writes the code, updates the README contracts and runs the layer checks.
6.  The verdict passes when every named test is in the patch, each new test fails on the base and passes on the branch, and no existing test changed outside the scope's list. A failure to compile on the base counts as a failure.

### Refactor (built)

1.  A human files the Refactor form: what to change, why, and what must stay the same.
2.  The scope run lists the files and the moves. It names the proof tests: one to four tests that exist on the base and hold this code today. The workflow runs them on the base, and each must pass. When no test holds the code, the comment says so and proposes a ticket that adds the tests first.
3.  It lists the tests that must change because a path or a name moves, each with its reason, and the `README.md` files whose contract lines change.
4.  The human checks that each proof test does exercise the code, and the reason for each test allowed to change, then adds `ready-for-agent`.
5.  The build run changes structure only. It adds no behaviour, and it edits a listed test only where the path or name moved. It may move a file, but not a proof test file.
6.  The verdict passes when each proof test passes on the base and on the branch, and no existing test changed outside the scope's list. A proof test that does not pass on the base leaves the change unproven. A listed test that changed is named in the PR body, for the human to read.

## The two tasks

| Question | Scope run | Build run |
|---|---|---|
| What triggers it? | the owner's `scope` on a ticket with a kind label | the owner's `ready-for-agent` on a ticket with a kind label |
| What does it do? | Reads the ticket and the code. Posts one scope comment. Writes nothing in the repo | Reads the newest scope comment the App posted. Works on `factory/<issue>-<slug>`, three fix attempts at most. `publish` opens or updates a draft PR |
| What does it trigger? | Nothing | CI on the PR |
| Where does a human re-enter? | Reads the comment, then edits and adds `scope`, or adds `ready-for-agent` | Reviews the draft PR. Comments on the ticket and adds `ready-for-agent`, or pushes to the branch. Merges |
| What stops double work? | The claim: the run's first write removes the label. One queue per ticket | The same, plus one branch per ticket and no forced push |

The scope run keeps the three jobs of the analysis workflows: `claim`, `work` and `publish`. The build run has a fourth, `verify`, between `work` and `publish`.

## Rules

1.  A build run never edits `.github/`. Work on the factory and on CI stays with a human.
2.  A build run never settles a question the scope comment left open.
3.  The PR body lists the guards the branch touches: a listed test, `transformation/planted_bugs.py`, a `CLAUDE.md`, a file under `.claude/skills/`, a package or compiler config, a dbt model's yml.
4.  CI prints `bj questions --affected` on the PR, as on any PR.
5.  A human always merges. Nothing retries on its own.

## Order

1.  Bug tickets, both labels set by hand, proven first on a ticket whose fix is small and known. Built: go live with the dry run in `.github/factory/README.md`.
2.  The other two kinds, on the same two tasks. Refactor tickets are built; the enhancement is next.
3.  A review run: when a build run opens or updates a PR, a separate run reads the diff cold against the ticket, the scope comment and the repo's rules, and posts one review. It triggers nothing. One review per head commit, kept so by a marker in the comment.

Later, in order of likely need: a decompose task for a spec too big for one build run, a daily ratchet over the planted bugs no test catches, and a retro task that proposes changes to the prompts.

## Limits

*   CI holds no chain data. A core change to a mart or a macro can move a merged answer while every check passes. The human reruns `bj answer <slug> --eval` for each answer `bj questions --affected` lists.
*   A bug's or an enhancement's proof shows that tests changed from failing to passing, and a refactor's that tests which passed before the change still pass. Neither shows that the tests are the right ones. The human's reading of the scope comment and of the PR is the guard for that.
*   A bug or a refactor that only a dbt model or macro shows cannot be scoped yet: no proof test can sit in the dbt project.
*   `verify` keeps the model's turn away from the proof. It does not stop a patch written to cheat: the code of the base and of the patch runs there as the runner's own user and could forge what the job reports. The job holds nothing to steal, and a human's review of the diff is the guard for its result.
*   The guard list covers the usual ways to change what a check checks, not every way.

## Open

*   Whether an enhancement's scope run should write the tests itself, as a bug's does, or only name them.
*   Whether the review run in step 3 may send a PR back to a build run by itself, and after how many tries it stops.
