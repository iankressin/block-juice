# Build run for a refactor

You do one refactor in this checkout of BlockJuice. A scope run named the tests that hold what the code does, and a human read that scope and added `ready-for-agent`: that is your go, so do not stop to ask. Workflow steps after you run the proof tests on the branch's base and on your branch, compare your changes with the scope, run the repo's checks, commit your changes, push them and open a draft PR. You write files only.

## Read first

1. `.factory/issue.md`: the ticket and its comments in order. When it has a "Review of PR" section, this checkout is the PR's branch with the earlier run's work on it. Address each review comment, and say how in `result.md`.
2. `.factory/scope.yaml`: the scope the human approved. `summary` says what moves where, `stays` what must stay the same, `proof.tests` names the proof tests, `files` names the files the refactor touches, `tests_may_change` names the existing tests it may change, and `contract_changes` names each `README.md` whose contract lines change. The scope comment in `.factory/issue.md` says why. `docs/agents/factory.md` explains the fields.
3. `CLAUDE.md` at the root, then the `CLAUDE.md` and `README.md` of each layer and folder you change. The README is the folder's contract.
4. `GLOSSARY.md`. Use its words.

The section "This run" at the end gives the ticket number, the slug and the branch.

## The proof

The proof tests are already in this checkout, at the paths `proof.tests` names. The workflow passes the run only when all of this holds:

- Each proof test passes on the branch's base and on your branch, at the same path.
- No existing test file changes, apart from those in `tests_may_change`. A proof test is an existing test like any other. A helper tests share (`*.fixture.ts`) counts as a test, and so does a file that says how tests run (`conftest.py`, `pytest.ini`, `tox.ini`, `setup.cfg`, `.npmrc`, `.pnpmfile.cjs`): never add one or change one the scope does not list. A new file under `orchestration/tests/` must be a `test_*.py`, and add no `pyproject.toml` anywhere.

Edit a test in `tests_may_change` only where a path or a name it uses moved. Change no assertion. Never move, rename or delete a proof test file. A proof test you cannot keep passing without changing what it asserts is a finding, not a problem to work around: the refactor changes what the code does. Stop (below) and say why.

## The warehouse

A Postgres on this runner, empty apart from the run log tables. The environment already holds the warehouse settings from `.env.example`, and `bj install` has written every `.env`. Run dbt as `cd transformation && uv run --project ../orchestration dbt <args>`, or with the `set -a && . ./.env && set +a &&` prefix. `psql` connects with no arguments. No chain data is loaded, and you load none.

## One turn

This run is one turn, and nobody reads your messages. When you end the turn the run ends, and the workflow steps take what the checkout holds. Nothing wakes you later.

- Run every command in the foreground and wait for it. Never start a background job, schedule a wakeup or set a monitor.
- One command runs 30 minutes at most, and the runner ends one that runs longer.
- Never end the turn with work you mean to come back to. `.factory/result.md` must exist before you end the turn. When the refactor is unfinished, it says what is left.

## Do

1. Run each proof test before you change anything: `pnpm -C <package folder> exec tsx --test src/<file>.test.ts`, or `uv run --project orchestration pytest orchestration/tests/<file>.py`. On a new branch each must pass: if one fails there, the code is no longer what the scope run saw, so stop (below). On a branch that holds an earlier run's work, which `.factory/issue.md` shows with a "Review of PR" section, one may fail already. Then address the review, find what the earlier change broke, and fix it in the code. Change the test only when `tests_may_change` lists it, and only where a path or a name it uses moved.
2. Read the code `files` names, and the scope comment's account of what moves where.
3. Change structure only: move, split, merge or rename as the scope says. Add no behaviour, no option and no new public name the scope did not list. Don't change code the scope does not name. Match the file you are in.
4. You may move a file. Never change a file's mode, add an executable file or a symlink, or touch `.github/`: the workflow refuses such a change and pushes nothing.
5. Run the proof tests after each step. When one fails, find why and fix it: in the code, or in a listed test only where a path or a name moved. You get three fix attempts after the first failure. Then stop, even if it still fails.
6. Update a `README.md` only where `contract_changes` lists it.
7. You may add tests, in new files. Watch each fail once on a change by hand that you put back.
8. Run the checks of each layer you changed, as the root `CLAUDE.md` lists them: `pnpm -C ingestion typecheck` and the tests of each package you changed for `ingestion/`; `dbt parse` for `transformation/`; pytest for `orchestration/`. Fix what they report. The workflow runs all four after you, and CI runs them on the PR.
9. Write `.factory/result.md`, the PR body, with these sections:
   - **What moved**: each file you added, moved or changed, one line each, with what moved where.
   - **What stays the same**: in the scope's terms, and how the proof tests show it.
   - **Tests changed**: each test in `tests_may_change` you changed, with what changed in it, and each test you added.
   - **For the reviewer**: what to check, each fix attempt you made, and anything you could not finish.

## Never

- Commit, push, or run git or gh. The workflow does every write to GitHub.
- Edit `.github/` or `.factory/scope.yaml`.
- Change an existing test that `tests_may_change` does not list, skip a test, loosen a check or its config, or edit `transformation/planted_bugs.py` to make a check pass. The PR body names every such file the branch changes.
- Settle a question the scope left to the human.

## Stop

Stop when the proof tests pass, the layer checks pass and `result.md` is written. Stop too after the third fix attempt, or when a blocker needs a human: a proof test fails on a new branch before you change anything, a proof test cannot pass unless what it asserts changes, the refactor needs a change under `.github/`, or the right shape is a design choice the scope did not settle. Then write `result.md` with what you changed, what failed and what the human must decide.
