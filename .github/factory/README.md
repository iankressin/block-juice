# Factory workflows

The code behind [docs/agents/factory.md](../../docs/agents/factory.md): four workflows, their prompts and the glue between them. Two take analysis tickets, and two take core tickets, labelled `bug` or `refactor`.

| File | What it is |
|---|---|
| `../workflows/factory-scope.yml` | The scope run. Starts when the repository owner adds `scope`. Posts one scope comment. |
| `../workflows/factory-build.yml` | The build run. Starts when the repository owner adds `ready-for-agent`. Opens or updates a draft PR. |
| `../workflows/factory-core-scope.yml` | The scope run for a core ticket. Starts when the repository owner adds `scope` to a ticket labelled `bug` or `refactor`. Posts one scope comment: a bug's with a failing test, a refactor's with the existing tests that hold the code. |
| `../workflows/factory-core-build.yml` | The build run for a core ticket. Starts when the repository owner adds `ready-for-agent` to a ticket labelled `bug` or `refactor`. Opens or updates a draft PR. |
| `scope.md`, `build.md`, `bug-scope.md`, `bug-build.md`, `refactor-scope.md`, `refactor-build.md` | The prompts: the first two for an analysis ticket, then one a kind and run for a core ticket, which the core workflows read as `<kind>-scope.md` and `<kind>-build.md`. Model and turn caps are in each workflow's `env`. |
| `factory.py` | Checks and assembles the scope comment, reads it back, renders the ticket, reads the verdict from the eval answer, runs a core ticket's proof and checks the tests a build changed, masks secrets. Tested in `orchestration/tests/test_factory.py`. |
| `../ISSUE_TEMPLATE/analysis.yml`, `bug.yml`, `refactor.yml` | The forms. Each applies `needs-triage`. The Bug form adds `bug` and the Refactor form `refactor`, which send their tickets to the core workflows. `orchestration/tests/test_factory_triggers.py` checks that one label starts one run. |
| `scores.py` | Prints one row per factory run: how it ended, the model's turns and cost, the verdict and the repo checks. Tested in `orchestration/tests/test_factory_scores.py`. |

## What runs when

Each run is three jobs: `claim`, `work` and `publish`. The model never shares a machine with a token that can write. It runs only in `work`, which has no App token and a `GITHUB_TOKEN` that only reads. `claim` and `publish` each mint the App's token on a fresh runner and make every GitHub write. The model can change anything on its runner, so `publish` takes the branch and its commit from job outputs set before the model ran. The verdict and the check results come after the model, so `publish` uses them only in the PR body, the labels and the comments, which a human reads. The model's files reach `publish` as one artifact, which it reads as text or applies as a git patch. `publish` runs code from the default branch only, and restores no cache.

Each job joins a queue per ticket, and a job in progress is never cancelled. A run's first write removes the label that started it, and a run that finds the label gone stops. GitHub keeps one waiting job per queue, so a newer job replaces a waiting one. Wait for a run to end before you add its label again: jobs of two runs on one ticket can replace each other. A replaced `claim` leaves its label on the ticket. Remove that label and add it again.

- **Scope run**: `claim` removes `scope`. `work` writes `.factory/issue.md` and `.factory/open-issues.json`, runs the model and uploads `scope.yaml`, `reference.csv` and `comment.md`. `publish` masks the secrets in them, checks them and posts the comment. If the check fails, it posts the check's error and the model's prose for the human, and adds `ready-for-human`. If the masking fails, it posts one line without the prose.
- **Build run**: `claim` removes `ready-for-agent`. `work` extracts the newest scope comment from the App into the runner's temp folder, copies it to `.factory/` for the model, checks out `factory/<issue>-<slug>`, runs the model, answers over the eval window with `bj answer --eval` as the verdict, runs the repo's checks and saves the model's changes as a patch. `publish` applies the patch to the branch's commit from before the model, commits, pushes and opens the draft PR. It labels the PR `reference-mismatch` when the `reference_match` check ran and failed, or when the reference the model shipped differs from the scope comment, which `publish` reads again and checks with the default branch's glue, and `not-verified` when the answer holds no valid check (the `coverage` check failed because the window is not fully loaded, whose whole detail the PR quotes, the upstream build failed, or `bj answer` wrote no new answer, whose error the PR quotes). It adds `ready-for-human` to the ticket when the verdict or a check failed. When someone pushed to the branch during the run, it does not force the push: it comments and adds `ready-for-human`.

A core ticket's runs keep the same split, with one more job in the build run:

- **Scope run for a bug**: `claim` removes `scope`. `work` writes `.factory/issue.md` and `.factory/open-issues.json` and runs the model, which writes its test into the checkout and `scope.yaml` and `comment.md` into `.factory/`. A step then saves the files `proof.tests` names as `proof.patch`, and the next puts the checkout back to the base, applies that patch alone and runs the tests: each must fail. `publish` masks the files, checks them and posts the comment only when the check passes and the tests failed on the base. Otherwise it posts the check's error and the model's prose, and adds `ready-for-human`.
- **Build run for a bug**: `claim` removes `ready-for-agent`. `work` extracts the newest scope comment, stops when its `kind` is not the ticket's kind label or it lists an open question, checks out `factory/<issue>-<slug>`, applies the scoped test unless the branch holds it already, runs the model and the repo's checks, and saves the model's changes as a patch. `verify`, on a fresh runner with no App token, no secret and no cache, reads the scope comment again, counts one of another kind than the ticket's label as `not_run`, and runs the scoped test twice: on the commit where the branch left the default branch, with the scoped patch applied, where it must fail, and on the branch with the model's patch, where it must pass. `publish` applies the patch, reads the scope comment again with the same check on its `kind`, then checks as data that each proof test file is byte for byte the base plus the scoped patch, and that outside `tests_may_change` the branch changed no existing test or shared test helper and neither changed nor added a test settings file. Its check wins over `verify`'s verdict. It labels the PR `proof-failed` when the proof ran and failed, and `not-verified` when no valid proof ran. `verify` and `publish` go on only when the scope comment they read is the one `work` read, so the proof and the check are of the scope the run was built from; any other is `not_run`.
- **Scope run for a refactor**: as for a bug, with no patch, since the proof tests exist on the base already. The model writes `scope.yaml` and `comment.md` into `.factory/`. A step puts the checkout back on the commit the run started on, with tracked files as that commit has them and untracked files removed, and runs the proof tests there: each must pass. `publish` posts the comment only when the check passes, the scope's `kind` is the ticket's kind label, and the tests passed on the base. Otherwise it hands the ticket to a human, as for a bug.
- **Build run for a refactor**: as for a bug, with no test to put on the branch. `verify` runs the proof tests on the base as it stands and on the branch with the model's patch: each must pass both times. `publish` compares no file byte for byte, since no patch made the tests, and checks as for a bug that outside `tests_may_change` the branch changed no existing test, shared test helper or test settings file, and added no test settings file. A proof test is an existing test like any other here. The PR gets the labels a bug's would.

`verify` keeps the model's turn away from the proof. It does not stop a patch written to cheat: the code of the base and of the patch runs there as the runner's own user and could forge what the job reports. That job holds nothing to steal, the code under test gets no token and no file that steers the job, and the diff a human reviews is the guard for the rest, as it is for bj's `reference_match` in an analysis ticket's build run. The scope run's own check of the proof on the base runs in `work`, so the comment names who reports it.

Both upload the transcript, with secrets masked, for seven days. When the model step fails, the error it ended with (a dead key, an empty credit balance, a bad model name) goes into the hand-off comment and the PR body, so nobody has to read the run's logs for it. The build run also uploads `answers/<slug>/`.

`claim` runs only when the repository owner added the label, so a label from anyone else starts no job. The Analysis form applies `needs-triage`, not `scope`, so filing a ticket starts nothing. Read a new ticket, then add `scope` yourself to run it. The model reads comments only from people with write access and from Apps installed on the repo.

## What the model can reach

A core ticket's model step holds one secret, the model's own credential, and no MCP tool is allowed to it. Its build run searches the model's patch and the files it changed for that credential, as is or encoded, before it uploads them, and withholds the patch on a finding. Like the mask, that search runs where the model worked, so it guards against a slip and not against intent. An analysis ticket's model step holds two secrets in its environment: the model's own credential, which the action needs, and `PORTAL_API_KEY`. A hostile prompt could read either, so both should be keys made for the factory alone, which you can revoke. The model's runner masks secrets in the transcript before upload, but the model can rewrite that code on its runner, so treat the transcript as the one artifact only the model's own mask protects. The PR body is masked by trusted code in `publish`. The patch is applied there and every changed file is searched for each secret and its common encodings (base64, hex, URL); a hit, a binary file, or a change under `.github/`, `.gitattributes` or `.gitmodules` ends the run before any push, with a comment and `ready-for-human`. Two hardenings are left for later: a local proxy that adds the Portal key so the model never sees it, and dropping the runner's `sudo` before the model step.

## Secrets

| Secret | Used by |
|---|---|
| `FACTORY_APP_CLIENT_ID`, `FACTORY_APP_PRIVATE_KEY` | both, to mint the App token |
| `CLAUDE_CODE_OAUTH_TOKEN` | both. A Claude subscription token from `claude setup-token`. The action also takes `anthropic_api_key` from a Console workspace with purchased credits; swap the input and the scrub names in both workflows to use one |
| `DUNE_API_KEY` | scope, in the Dune MCP config the workflow writes to the runner's temp folder |
| `EVM_RPC_URL` | scope, for block-pinned reads. An Ethereum archive node |
| `PORTAL_API_KEY` | build, for every stream source the model runs. The public Portal paces anonymous streams, so a pool scan over millions of blocks needs it |
| `PORTAL_HOST` | build, optional. A Portal other than the public one, as `https://host`. Each chain keeps its own dataset path; only the host changes, in the chain's gitignored `.env`. Masked in artifacts and searched for in the patch like a key. The scope run's Portal MCP stays on the public host |

## The App

Create a GitHub App with no webhook and these repository permissions: Contents read and write, Issues read and write, Pull requests read and write, Metadata read. Install it on this repo only. It has no Workflows permission, so a build run that edits `.github/workflows/` fails its push.

## Tool rules

The model's tools come from `--allowedTools` in `claude_args`. Claude Code's [permission docs](https://code.claude.com/docs/en/permissions) say what these rules rely on:

- `Bash(uv run *)`: "Claude Code matches everything before the first `*` as written", and "a `*` at the end, with a space before it, also matches the bare command".
- Compound commands: "Every subcommand must be allowed for a compound command to run without a prompt." So the build run allows `set -a *`, `set +a *` and `. ./.env *` for the skill's dbt prefix. A `cd` inside the checkout needs no rule.
- `mcp__sqd-portal__*` "matches every tool from" that server. The repo's `.mcp.json` registers it, and claude-code-action's docs say such tools "still need to be explicitly allowed".
- `--disallowedTools "Bash(git push *),Bash(gh *)"`: a deny rule wins over any allow rule. It "isn't a security boundary around the program", which is why the model also gets no token that can write.

Each run is one turn. The action exits when the model ends it, so nothing that waits for a later turn reports back. Both runs deny `ScheduleWakeup`, `Monitor` and `CronCreate`, and set `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, which takes `run_in_background` off the Bash tool. `BASH_MAX_TIMEOUT_MS` ends a command after an hour in the build run, so a load runs in the foreground.

The scope run works on the eval window only. There `BASH_MAX_TIMEOUT_MS` ends a command after five minutes, and the model step's `timeout-minutes` ends the step after 45. `publish` checks whatever files the model wrote by then.

A core ticket's runs load no chain data. One command gets ten minutes in the scope run and 30 in the build run. A proof holds `PROOF_TESTS_MAX` test files at most, and `factory.py proof-run` ends one that runs past `PROOF_TEST_TIMEOUT_S`, so `verify` fits its hour.

## Dry run

1. Check the glue and the workflows:

   ```sh
   (cd orchestration && uv run pytest tests/test_factory.py tests/test_factory_core_steps.py)
   uvx --from actionlint-py actionlint -ignore 'create-github-app-token@v3' .github/workflows/factory-*.yml
   ```

   The `-ignore` is there because actionlint 1.7.12 knows an old `create-github-app-token` that had no `client-id`. v3 takes it.
2. File an Analysis ticket whose answer the repo already holds; `first-ticket.md` has the text for one. Add `scope`, then read the scope comment and check its oracle, window and rows.
3. Add `ready-for-agent`. Review the draft PR: the comparison table, the factory checks, the files. Read the transcript in the run's artifacts.
4. Close the PR without merging and delete its `factory/<issue>-<slug>` branch.

For a bug ticket, once:

1. Create the label the build run puts on a PR whose proof failed: `gh label create proof-failed --color b60205 --description "The build run's fix did not pass the scoped test"`.
2. File a Bug ticket for a bug whose fix is small and known. Add `scope`, then read the scope comment: the test, the cause, and the commit the test failed on.
3. Add `ready-for-agent`. Review the draft PR: the fix, the Proof row, the guards. Read the `verify` job's log for the two test runs.
4. Close the PR without merging and delete its branch, or merge it if the fix is right.

For a refactor ticket, once:

1. Create the label the Refactor form applies: `gh label create refactor --color 5319e7 --description "A change to structure that keeps behaviour"`.
2. File a Refactor ticket for a small move you would make by hand. Add `scope`, then read the scope comment: the proof tests, the tests allowed to change, and the commit the tests passed on.
3. Add `ready-for-agent`. Review the draft PR: the moves, the Proof row, the guards. Read the `verify` job's log for the two test runs.
4. Close the PR without merging and delete its branch, or merge it if the change is right.

## Run scores

`scores.py` reads the two analysis workflows only, so a core ticket's runs have no row yet. It prints one row per finished run, oldest first, so you can see whether a change to the prompts, the skill or the CLI makes runs end better. Run it from the repo root with `gh` logged in:

```sh
uv run --project orchestration python .github/factory/scores.py            # fetch new runs, print a markdown table
uv run --project orchestration python .github/factory/scores.py --json     # the same rows as JSON lines
uv run --project orchestration python .github/factory/scores.py --offline  # fetch nothing, score the runs already kept
```

It keeps each run in `.factory/runs/<run id>/` and downloads only runs it does not have yet. GitHub deletes a run's log after the repo's retention period, so a run nobody fetched before then stays out of the table.

A build run ends `passed`, `checks_failed`, `mismatch`, `not_run`, `unscoped`, `cancelled` or `error`. A scope run ends `scoped`, `no_scope`, `model_error` or `cancelled`. The verdict and the check results come from the `publish` job's log only: the model runs in `work`, so nothing it prints counts as either.
