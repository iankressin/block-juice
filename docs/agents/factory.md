# The factory

How tickets become PRs without a human at the keyboard: an analysis ticket becomes a pipeline PR, a bug ticket a fix, and a refactor ticket a change to the code's shape. The design is in [docs/adr/0001-software-factory.md](../adr/0001-software-factory.md), and [docs/adr/0002-core-tickets.md](../adr/0002-core-tickets.md) adds bug and refactor tickets. This page is the operating contract: the labels, the runs, and the files that cross between them.

## Labels

| Label | Who sets it | What happens |
|---|---|---|
| `scope` | the repository owner, after reading a new ticket or to run scope again | a scope run starts |
| `ready-for-agent` | the repository owner, after reading the scope comment | a build run starts |
| `ready-for-human` | a build run that failed, or a human | nothing. A human reads the ticket and the draft PR |
| `bug` | the Bug form on filing, or the repository owner before `scope` | nothing by itself. It makes the ticket a bug ticket, so `scope` and `ready-for-agent` start the runs under [Bug tickets](#bug-tickets) |
| `refactor` | the Refactor form on filing, or the repository owner before `scope` | nothing by itself. It makes the ticket a refactor ticket, so `scope` and `ready-for-agent` start the runs under [Refactor tickets](#refactor-tickets) |
| `reference-mismatch` | a build run, on the PR | the `reference_match` check ran and the pipeline did not match within tolerance, or the reference the build shipped differs from the scope |
| `not-verified` | a build run, on the PR | the answer holds no valid `reference_match` check: the `coverage` check failed because the eval window is not fully loaded, the upstream build failed, or `bj answer --eval` wrote no new answer (the PR then quotes bj's error), or `publish` could not check the shipped reference. The pipeline is unproven, not wrong. On a bug or refactor ticket's PR: no valid proof ran, so the change is unproven |
| `proof-failed` | a build run, on a bug or refactor ticket's PR | a proof test does not pass on the branch, the test a bug's build shipped differs from the scope, or the branch changes a test the scope does not list |

Only the repository owner's `scope` and `ready-for-agent` start a run. Anyone can file a ticket, which the form labels `needs-triage`, and the same labels from anyone else start nothing. A run reads the ticket's title and body as they were when the label went on, so after an edit, add the label again.

A run's first write removes the label that started it. That is the claim. A second run on the same ticket queues behind the first and finds the label gone, so it exits at once.

Never add `scope` or `ready-for-agent` from inside a run. A run that needs a human ends with `ready-for-human` and a comment.

## Runs

**Scope run.** Reads the ticket. Picks an eval window of a day or a few thousand blocks. Computes the reference from an oracle independent of SQD Portal, in the order protocol API, Dune, block-pinned RPC, with Portal MCP as the declared fallback. Estimates the full window's load. Works on the eval window only and never computes the ticket's full answer, which is the build run's and the operator's work. Posts one scope comment. Writes nothing in the repo.

**Build run.** Reads the latest scope comment. Checks out `factory/<issue>-<slug>`, resuming it when it exists. Drives the bj skill to build what the analysis needs, ships the reference as `answers/<slug>/reference.csv` and a `reference` key in `question.yaml`, loads the eval window only, and runs `bj answer <slug> --eval` as its eval loop, three fix attempts at most. The eval window is a day or a few thousand blocks whatever the ticket asks for, small enough to load through the public Portal in minutes; the ticket's full window runs on the operator's warehouse after the merge. A scan that does not shrink with the window, such as pool discovery from a token's first pool, is the exception the scope comment must call out. Opens or updates a draft PR. On a failed verdict the PR gets `reference-mismatch`, or `not-verified` when the answer holds no valid check, and the ticket gets `ready-for-human`. The run never merges and never marks the PR ready for review.

Both run on GitHub Actions as the factory's GitHub App. The workflows are `.github/workflows/factory-scope.yml` and `factory-build.yml`; the prompts and glue are under `.github/factory/`. A ticket labelled `bug` or `refactor`, a core ticket, goes to `factory-core-scope.yml` and `factory-core-build.yml` instead, so one label starts one run.

A core ticket carries exactly one kind label, `bug` or `refactor`. The kind picks the prompts and the proof. Each core run's `claim` job reads it from the ticket's labels. On a ticket that carries both, or neither by then, it removes the label that started the run, comments, adds `ready-for-human` and claims nothing. The scope comment must be of the ticket's kind too. A scope run posts no scope comment whose `kind` differs from the ticket's kind label: it hands the ticket to a human with the reason. A build run stops when the newest scope comment's `kind` differs from the label, since the ticket's label changed after its scope run: add `scope` to run one. `verify` and `publish` read the comment again and compare its `kind` with the label too: a comment of another kind leaves the proof `not_run`. They go on only when it is the comment `work` read, so the proof and its check are of the scope the run was built from: any other comment leaves the proof `not_run` too.

## The scope comment

The build run reads it by machine, so its shape is fixed. It starts with `<!-- factory:scope -->`, then prose for the human, then a fenced `yaml` block and a fenced `csv` block.

The `yaml` block carries `slug`, `question`, `oracle` (`kind`, `ref`, `independent_of_portal`, `covers`), `window` (`chain`, `from`, `to`, `blocks`), `tolerance` (`kind` absolute or relative, `value`), `reference` (`key` columns, `value` column), `full_window` (`from`, `to`, `blocks`, `estimate_minutes`) and `duplicates` (issue numbers). The `csv` block is the reference table: the key columns, the value column, one row per expected result.

To change the reference, edit the ticket or reply, then add `scope` again. The newest scope comment wins.

## The reference

- File: `answers/<slug>/reference.csv`, the scope's reference rows, byte for byte. Git tracks it.
- Key: `reference` in `answers/<slug>/question.yaml`, with `analysis`, `key`, `value`, `tolerance` and `oracle` from the scope comment. The analysis returns the reference's rows over a window.
- Check: `bj answer <slug> --eval` compares the analysis's rows over the eval window with the file and records `reference_match` in the eval `answer.json`. A full run does not check it. `bj check` refuses that name.
- Verdict: the verdict step builds what the analysis reads from the committed code, deletes the model's eval `answer.json`, runs `bj answer <slug> --eval` and reads `reference_match` from the new file. That step runs on the model's runner, so the model can reach its result; a human's review of the PR is the guard for it. Then `publish`, on a runner the model never touched, reads the scope comment again with the default branch's glue and compares it with the `answers/<slug>/reference.csv` and `reference` key that the patch ships. A changed row, header, key, value column or tolerance is a mismatch, whatever bj found; the rows may come in any order. A stale or missing answer, a failed `coverage` check, a missing check or a failed upstream build is `not-verified`. With no answer, the PR quotes the error bj ended with; with a failed `coverage` check, the check's whole detail, made one line of 500 characters at most.
- CI builds no reference: the check needs chain data, and CI holds none.

## Bug tickets

A bug ticket is a ticket labelled `bug`. The Bug form sets the label. On a ticket written by hand, add `bug` first and `scope` after it: the label event that starts a run carries the ticket's labels as they were at that moment.

The human does what they do for an analysis ticket: add `scope`, read the scope comment, add `ready-for-agent`, review the draft PR, merge. What differs is what the build run must match. An analysis has a reference from an oracle. A bug has a **proof**: one failing test, which the scope run writes and the human reads.

**Scope run.** Reads the ticket and the code. Reproduces the bug as a test that fails because of the bug, and names the cause. Changes nothing but the test files. The workflow saves those files as a patch, puts the checkout back to the base, applies that patch alone and runs them: each must fail. That check runs on the runner the model worked on, so the comment says who reports it, and the build run proves it again. Then it posts one scope comment. When the run cannot reproduce the bug, or the test passes on the base, it posts what it tried and the ticket gets `ready-for-human`. It writes nothing in the repo.

**Build run.** Reads the latest scope comment and stops when it lists an open question. Checks out `factory/<issue>-<slug>`, resuming it when it exists, and puts the scoped test on it. Fixes the bug, three fix attempts at most, and runs the checks of each layer it changed. Opens or updates a draft PR. On a failed proof the PR gets `proof-failed`, or `not-verified` when no valid proof ran, and the ticket gets `ready-for-human`. The run never merges and never marks the PR ready for review.

### The scope comment of a bug ticket

It starts with the same marker, `<!-- factory:scope -->`, then prose for the human and the commit the test failed on, then a fenced `yaml` block and a fenced `diff` block.

The `yaml` block carries `slug`, `kind` (`bug`), `summary`, `cause`, `proof.tests` (the test files the patch adds or changes, four at most), `files` (where a fix should go: a guide, not a fence), `tests_may_change` (existing tests, test helpers or test settings the fix must change, such as a test that asserts the bug), `open_questions` and `duplicates` (issue numbers). The `diff` block is the proof as a git patch. It touches the files in `proof.tests` and nothing else, by git's own reading of it. The prose may hold no HTML comment and no open code fence, and the comment must read back as the files that were checked, so the prose can neither hide the test from the human nor change what the build run reads.

A proof test file sits where CI runs it: `*.test.ts` under `ingestion/lib/src/`, or directly in `ingestion/sources/<package>/src/`, or `orchestration/tests/test_*.py`. A bug that only a dbt model shows has no such place yet, so the scope run hands it to a human.

To change the test, edit the ticket or reply, then add `scope` again. The newest scope comment wins.

### The proof

The verdict passes only when all three hold:

- **The scoped test fails on the branch's base and passes on the branch.** The `verify` job runs it on a fresh runner with no token that can write and no secret. The base is the commit where the branch left the default branch, with the scoped patch applied. The branch is what `publish` will push. The job reads the scope comment again, so the test it runs is the one the human approved.
- **Each file in `proof.tests` ships byte for byte.** `publish` compares the file on the branch with the base plus the scoped patch, as data. So a build run cannot edit the test it must pass, and puts its own tests in other files.
- **No existing test changes, apart from those in `tests_may_change`.** The same holds for a helper tests share (`*.fixture.ts`) and for a file that only says how tests run (`conftest.py`, `pytest.ini`, `pytest.toml`, `tox.ini`, `setup.cfg`, `.npmrc`, `.pnpmfile.cjs`), and such a settings file may not be added either. Nor may a new `pyproject.toml`, or a new file in a test folder that is not itself a test. `publish` lists what the branch changed since its base. With none of these changed, CI's TypeScript and Python tests on the PR are the base's tests on the branch's code.

A test that does not pass on the branch, a shipped test that differs, or a changed test the scope does not list is `proof-failed`. A scoped test that does not fail on the base, a test file pytest could not collect, a patch that no longer applies, a failed install, or a check that could not run is `not-verified`. `publish`'s own checks win over what `verify` reported.

The PR body names each guard the branch adds, changes or deletes: a test in `tests_may_change`, `transformation/planted_bugs.py`, a `CLAUDE.md`, a file under `.claude/skills/`, a `package.json`, a `tsconfig`, `pnpm-workspace.yaml`, `mise.toml`, `orchestration/pyproject.toml`, `transformation/dbt_project.yml` or a yml under `transformation/models/`. dbt keeps a model's unit tests in that yml. Read each one. The list covers the usual ways to change what a check checks, not every way.

The proof shows that the test went from failing to passing. It does not show that the test is the right one: reading it in the scope comment is the human's part.

`verify` keeps the model's turn away from the proof, since the model never touched that runner. It does not stop a patch written to cheat: the code of the base and of the patch runs there as the runner's own user, and could forge what the job reports. The diff a human reviews is the guard for that.

## Refactor tickets

A refactor ticket is a ticket labelled `refactor`. It asks to change the code's shape (where code lives, how it is split, what its parts are called) and to leave what the code does as it is. The Refactor form sets the label. On a ticket written by hand, add `refactor` first and `scope` after it.

The human does what they do for a bug ticket. What differs is the proof. A bug's proof is a new test that fails on the base. A refactor's proof is up to four tests that exist on the base: the scope run names them, and they pass before the change and must pass after it.

**Scope run.** Reads the ticket and the code. Lists the files the refactor touches and where each moves, picks the proof tests, and lists the old tests that must change because a path or a name moves. The workflow puts the checkout back on the commit the run started on, with tracked files as that commit has them and untracked files removed, and runs the proof tests there: each must pass. That check runs on the runner the model worked on, so the comment says who reports it, and the build run proves it again. Then it posts one scope comment. When no test holds the code, the change would alter what the code does, a proof test file would have to move, only dbt could show the change, or a proof test does not pass on the base, it posts what it found and the ticket gets `ready-for-human`. It writes nothing in the repo.

**Build run.** Reads the latest scope comment and stops when it lists an open question. Checks out `factory/<issue>-<slug>`, resuming it when it exists. Changes the code's shape as the scope says, three fix attempts at most, and runs the checks of each layer it changed. Opens or updates a draft PR. On a failed proof the PR gets `proof-failed`, or `not-verified` when no valid proof ran, and the ticket gets `ready-for-human`. The run never merges and never marks the PR ready for review.

### The scope comment of a refactor ticket

It starts with the same marker, `<!-- factory:scope -->`, then prose for the human and the commit the tests passed on, then a fenced `yaml` block. It has no `diff` block, since the proof tests are on the base already. As for a bug, the prose may hold no HTML comment and no open code fence, and the comment must read back as the files that were checked.

The `yaml` block carries these keys, and no `cause`:

- `slug`: names the branch, `factory/<issue>-<slug>`.
- `kind`: `refactor`.
- `summary`: what moves where, in one sentence.
- `stays`: what must stay the same, as text: the behaviour, the public names and the contract lines the proof tests hold.
- `proof.tests`: the proof tests, 1 to 4 test files (`PROOF_TESTS_MAX`) that exist on the base, in the places a bug's proof test may sit.
- `files`: the files the refactor touches, a moved file at its old path and its new one. A guide, not a fence.
- `tests_may_change`: existing tests, test helpers or test settings that must change because a path or a name they use moves. A proof test may be one of them.
- `contract_changes`: each `README.md` whose contract lines change. It may be empty.
- `open_questions`: each a question only the human can answer. A build run starts with none.
- `duplicates`: the numbers of near-duplicate tickets.

To change the scope, edit the ticket or reply, then add `scope` again. The newest scope comment wins.

### The proof of a refactor

The verdict passes only when both hold:

- **Each proof test passes on the branch's base and on the branch.** `verify` runs them as it runs a bug's test, with no patch on the base. A proof test keeps its path: the run takes the scope's paths both times. A refactor that must move or rename one of its proof test files is out of scope, so the scope run stops and says so.
- **No existing test changes, apart from those in `tests_may_change`.** The rule is a bug's, helpers and settings files included. A refactor's proof test is an existing test like any other: the scope may list it when a path or a name it uses moves, and then the PR body names it among the guards. No file is compared byte for byte, since no patch made the tests.

How each proof test must end on the base:

| Kind | On the base each proof test must | Verdict when it does not |
|---|---|---|
| `bug` | fail | `not_run` |
| `refactor` | pass | `not_run` |

On the branch each must pass, for both kinds: a failed or missing file is `mismatch`, and one that could not run is `not_run`. `mismatch` puts `proof-failed` on the PR, and `not_run` puts `not-verified`. `publish`'s own check wins over what `verify` reported, as for a bug.

A core ticket's build run may move a file. `publish` reads git's summary of what the patch staged with rename detection off, so a move reads as a delete and a create, each with its file mode, and gets the checks a new file gets. A move that also changes the file's mode is refused, as any mode change is.

The proof shows that the code still passes the tests it passed before. It does not show that those tests hold what must stay the same: reading them in the scope comment is the human's part.

Not built yet: a refactor that only dbt models or macros can show, the enhancement kind, and rows in `scores.py` for a core ticket's runs. No proof test can sit in the dbt project, so the scope run hands such a refactor to a human.

## What a human does

1. File an Analysis ticket through the form, or read one someone else filed. Say why you want it and what counts. Add `scope`.
2. Read the scope comment. Check the oracle, the window and the definitions. Edit and relabel `scope` until it is right.
3. Add `ready-for-agent`.
4. Review the draft PR. To have the agent address review comments, comment on the ticket and add `ready-for-agent` again. To fix by hand, push to the branch.
5. Merge. Run the full window on your own warehouse with `bj answer`.

For a bug ticket:

1. File it through the Bug form, or read one someone else filed. Add `scope`.
2. Read the scope comment. Check that the test states the bug, that it fails for that reason, and that each test in `tests_may_change` does assert the wrong behaviour. Answer any open question on the ticket. Edit and relabel `scope` until it is right.
3. Add `ready-for-agent`.
4. Review the draft PR: the fix, the proof row, and each guard the PR body names. To have the agent address review comments, comment on the ticket and add `ready-for-agent` again. To fix by hand, push to the branch, and leave the files in `proof.tests` as they are.
5. Merge.

For a refactor ticket:

1. File it through the Refactor form, or read one someone else filed. Add `scope`.
2. Read the scope comment. Check that each proof test does exercise the code that moves and holds what must stay the same. Check the reason for each test in `tests_may_change`, and each contract line that changes. Answer any open question on the ticket. Edit and relabel `scope` until it is right.
3. Add `ready-for-agent`.
4. Review the draft PR: the moves, the proof row, and each guard the PR body names. To have the agent address review comments, comment on the ticket and add `ready-for-agent` again. To fix by hand, push to the branch, and change no test the scope does not list.
5. Merge.

## Secrets and setup

Repository secrets: `FACTORY_APP_CLIENT_ID`, `FACTORY_APP_PRIVATE_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `DUNE_API_KEY`, `EVM_RPC_URL`, `PORTAL_API_KEY`, and `PORTAL_HOST` when the build run should read a Portal other than the public one. A core ticket's runs use only the App's two secrets and `CLAUDE_CODE_OAUTH_TOKEN`, and need the `proof-failed` label to exist. The Refactor form needs the `refactor` label. The App is installed on this repo only, with issues, pull requests and contents read and write, and metadata read. `.github/factory/README.md` has the dry-run procedure.
