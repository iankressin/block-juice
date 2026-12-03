# 2. The factory takes bug tickets, with a failing test as the proof

Date: 2026-11-29
Status: Accepted

Refactor tickets joined on 2026-11-30, with existing tests as their proof: the scope run names them, and they must pass on the branch's base and on the branch. `docs/agents/factory.md` has their contract. The text below is the original record.

## Context

ADR 0001 lets the factory turn an analysis ticket into a pipeline PR. Work on the core of the repo (`ingestion/lib`, the `bj` CLI, the Dagster code, the docs) still needs hands at the keyboard for every bug, feature and refactor.

The factory's rule is that a build run must not grade its own work. An analysis ticket keeps it with a reference from an oracle. Core code has no oracle, so the rule needs another footing before the factory can take this work.

## Decision

The same factory takes **core tickets**, and a kind label says which kind a ticket is. Bug is the first kind. `docs/designs/factory-core-tickets.md` plans the other two, an enhancement and a refactor.

### Slots

Every slot keeps the product ADR 0001 gave it. A Bug issue form joins the Analysis form. The runner holds no chain or oracle secret for a bug ticket: its model step gets the model's credential and nothing else.

### Routing

The Bug form applies `needs-triage` and `bug`. The owner's `scope` and `ready-for-agent` labels start the runs, as for an analysis ticket. A ticket labelled `bug` goes to the core tasks and any other ticket to the analysis tasks, so one label starts one run. Each workflow's `claim` job reads the kind from the label event, and a test holds the four `if:` lines to that rule.

### The proof

What a build run must match is a **proof**: one failing test. The scope run writes it, the human reads it in the scope comment, and the build run must make it pass without changing it. Three checks make the verdict, and a machine runs all three:

1. The scoped test fails on the branch's base and passes on the branch.
2. Each file of the proof ships byte for byte as scoped.
3. No existing test, shared test helper or test settings file changes, and no test settings file is added, apart from those the scope comment lists. With none changed, CI's TypeScript and Python tests on the PR are the base's tests on the branch's code.

### Tasks

**Scope run.** Trigger: the owner's `scope` on a ticket labelled `bug`. It claims the ticket, reproduces the bug as a failing test, and names the cause. The workflow cuts the test files into a patch, runs them on the base with the patch alone, and posts one scope comment when each fails. The comment must read back as the files that were checked, and its prose may hide nothing from the reader. It writes nothing in the repo and triggers nothing. A human re-enters by reading the comment, then relabelling `scope` or adding `ready-for-agent`.

**Build run.** Trigger: the owner's `ready-for-agent` on a ticket labelled `bug`. It claims the ticket, refuses a scope comment that lists an open question, puts the scoped test on `factory/<issue>-<slug>`, and fixes the bug, three fix attempts at most. It opens a draft PR, labelled `proof-failed` or `not-verified` when the proof does not pass. It triggers CI on the PR and nothing else. A human always merges.

### Who checks what

The build run has four jobs. `claim` and `publish` hold the App's token, as before. `work` runs the model with read-only access and decides nothing about the fix. `verify` is new: a fresh runner with no token that can write, no secret and no cache, where the scoped test runs on the base and on the branch. `publish` does checks 2 and 3 as data, with the default branch's glue and the scope comment read again, and its result wins over `verify`'s.

An analysis ticket's verdict runs on the model's runner, since it needs the warehouse the model loaded. A bug's proof needs only the patch and a Postgres, which is why it can run where the model never was.

### Brakes

Every PR passes CI. Only the owner's label starts a run. Only a human merges. A factory patch never touches `.github/`, so work on the factory and on CI stays with a human. The PR body names the guards the branch touches: a listed test, `planted_bugs.py`, a `CLAUDE.md`, the skill, a package or compiler config, a dbt model's yml. Caps: three fix attempts, four proof test files of five minutes each, 45 minutes for the scope run's model step, three hours for the build run's `work` job and one hour for `verify`.

## Consequences

- The proof shows a test went from failing to passing. Whether it is the right test is the human's call, made on the scope comment before any fix exists.
- `verify` keeps the model's turn away from the proof. It does not stop a patch written to cheat: the base's code and the patch's code run there as the runner's own user and could forge what the job reports. The job holds nothing to steal, and a human's review of the diff stays the guard for its result.
- The scope run checks that the test fails on the base, but on the runner the model worked on. A wrong report there costs one build run, whose `verify` job proves it again.
- A proof test must sit where CI runs it: under `ingestion/` or in `orchestration/tests/`. A bug that only a dbt model shows cannot be scoped yet.
- A build run cannot edit a file the scoped test is in. The scope run puts the test in a new file when the fix must touch the old one.
- A core change to a mart or a macro can move a merged answer while every check passes, since CI holds no chain data. CI prints `bj questions --affected` on the PR, and rerunning those answers stays with the human.
- `scores.py` reads the analysis workflows only, so a bug ticket's runs have no row in the score table yet.
- Deferred: the enhancement and refactor kinds, a review run on each factory PR, a decompose task, a daily ratchet over the planted bugs no test catches.

The first bug ticket is one whose fix is small and known, so the loop is proven before it is trusted with a bug nobody understands.
