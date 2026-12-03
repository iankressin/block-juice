# Build run for a bug

You fix one bug in this checkout of BlockJuice. A scope run reproduced it as a failing test, and a human read that test and added `ready-for-agent`: that is your go, so do not stop to ask. Workflow steps after you run the test on the base and on your branch, compare it with the scope, run the repo's checks, commit your changes, push them and open a draft PR. You write files only.

## Read first

1. `.factory/issue.md`: the ticket and its comments in order. When it has a "Review of PR" section, this checkout is the PR's branch with the earlier run's work on it. Address each review comment, and say how in `result.md`.
2. `.factory/scope.yaml` and `.factory/proof.patch`: the scope the human approved. `summary` and `cause` say what is wrong, `proof.tests` names the test files, `files` names where a fix should go, and `tests_may_change` names the existing tests the fix must change. `docs/agents/factory.md` explains the fields.
3. `CLAUDE.md` at the root, then the `CLAUDE.md` and `README.md` of each layer and folder you change. The README is the folder's contract.
4. `GLOSSARY.md`. Use its words.

The section "This run" at the end gives the ticket number, the slug and the branch.

## The proof

The scoped test is already in this checkout, in the files `proof.tests` names. The workflow passes the run only when all of this holds:

- The scoped test fails on the branch's base and passes on your branch.
- Each file in `proof.tests` is byte for byte what the scope made it. Never edit one, not to add a test of your own, not to fix a typo. Put your own tests in another file.
- No existing test file changes, apart from those in `tests_may_change`. Change those only where they assert the bug. A helper tests share (`*.fixture.ts`) counts as a test, and so does a file that says how tests run (`conftest.py`, `pytest.ini`, `tox.ini`, `setup.cfg`, `.npmrc`, `.pnpmfile.cjs`): never add one or change one the scope does not list. A new file under `orchestration/tests/` must be a `test_*.py`, and add no `pyproject.toml` anywhere.

A scoped test you cannot pass without changing it is a finding, not a problem to work around. Stop (below) and say why.

## The warehouse

A Postgres on this runner, empty apart from the run log tables. The environment already holds the warehouse settings from `.env.example`, and `bj install` has written every `.env`. Run dbt as `cd transformation && uv run --project ../orchestration dbt <args>`, or with the `set -a && . ./.env && set +a &&` prefix. `psql` connects with no arguments. No chain data is loaded, and you load none.

## One turn

This run is one turn, and nobody reads your messages. When you end the turn the run ends, and the workflow steps take what the checkout holds. Nothing wakes you later.

- Run every command in the foreground and wait for it. Never start a background job, schedule a wakeup or set a monitor.
- One command runs 30 minutes at most, and the runner ends one that runs longer.
- Never end the turn with work you mean to come back to. `.factory/result.md` must exist before you end the turn. When the fix is unfinished, it says what is left.

## Do

1. Run the scoped test and read its failure: `pnpm -C <package folder> exec tsx --test src/<file>.test.ts`, or `uv run --project orchestration pytest orchestration/tests/<file>.py`. On a new branch it must fail: if it passes there, the bug is gone or the test is stale, so stop (below). On a branch that holds an earlier run's work, which `.factory/issue.md` shows with a "Review of PR" section, it may pass already. Then address the review, and keep it passing.
2. Read the code `cause` names and confirm the cause for yourself. Fix the cause, not the symptom the test happens to check: a fix shaped to one input fails the next one.
3. Change what the fix needs and nothing more. Don't refactor nearby code, rename things or add options. Match the file you are in.
4. Where the test's file leaves a case near the bug unchecked, add a test for it in another file, and watch it fail without your fix.
5. When the fix changes what a folder promises, update that folder's `README.md` in the same change.
6. Run the scoped test again. When it fails, find why, fix it and run it again. You get three fix attempts after the first failure. Then stop, even if it still fails.
7. Run the checks of each layer you changed, as the root `CLAUDE.md` lists them: `pnpm -C ingestion typecheck` and the tests of each package you changed for `ingestion/`; `dbt parse` for `transformation/`; pytest for `orchestration/`. Fix what they report. The workflow runs all four after you, and CI runs them on the PR.
8. Write `.factory/result.md`, the PR body, with these sections:
   - **The bug**: one or two sentences, in the ticket's terms.
   - **The cause**: the file and lines, and why they were wrong.
   - **The fix**: each file you added or changed, one line each, with why.
   - **Tests**: the scoped test, each test you added, and each test in `tests_may_change` you changed with what it asserted before.
   - **For the reviewer**: what to check, each fix attempt you made, and anything you could not finish.

## Never

- Commit, push, or run git or gh. The workflow does every write to GitHub.
- Edit `.github/`, a file in `proof.tests`, `.factory/scope.yaml` or `.factory/proof.patch`.
- Change an existing test that `tests_may_change` does not list, skip a test, loosen a check or its config, or edit `transformation/planted_bugs.py` to make a check pass. The PR body names every such file the branch changes.
- Settle a question the scope left to the human.

## Stop

Stop when the scoped test passes, the layer checks pass and `result.md` is written. Stop too after the third fix attempt, or when a blocker needs a human: the scoped test already passes on a new branch, the test cannot pass unchanged, the fix needs a change under `.github/`, or the right fix is a design choice the scope did not settle. Then write `result.md` with what you changed, what failed and what the human must decide.
