# ELT pipeline

Sources extract wallet balances and other chain data into the warehouse, dbt builds models from them, and Dagster schedules both.

## Language

### Ingestion

**Source**:
A package that reads one kind of data from one origin and fills one raw table.
_Avoid_: connector, extractor, job

**Stream source**:
A source that reads blocks in order through a Pipes stream instead of making calls. Each run resumes after its cursor. It makes no calls, so it has no dead letters: an error fails the run, and the next run resumes after the last batch that committed.
_Avoid_: indexer, pipe

**Load scope**:
One set of addresses and blocks a stream source loads beside its standing ones. It sits in `scopes/<name>/` of the source's settings folder and has a cursor and coverage records of its own.
_Avoid_: configuration, backfill

**Call**:
One request a source makes for data, described well enough to make again in a later run.
_Avoid_: request, query

**Record**:
One row a call produced, keyed so that a rerun replaces it instead of adding another.
_Avoid_: row, item

**Batch**:
The records and failed calls that a source hands over together.
_Avoid_: chunk, page

**Run**:
One execution of one source, from picking up its retries to recording its outcome.
_Avoid_: job, execution

### Warehouse

**Warehouse**:
The database that holds the raw tables, the dead letters and the run log, and in which dbt builds its models.
_Avoid_: target, database, DB

**Cursor**:
The last block a stream source loaded. Pipes keeps it in the warehouse's `_sync` table, saved with the batch it ends.
_Avoid_: offset, checkpoint

**Raw table**:
The warehouse table one source fills, which dbt reads as a source.
_Avoid_: target table, landing table

**Dead letter**:
A failed call, kept in the warehouse so a later run can make it again. Only a call source has them; a stream source makes no calls.
_Avoid_: retry queue item, failed job

**Pending dead letter**:
A dead letter that the next run retries.

**Parked dead letter**:
A dead letter that no run retries, because it failed too many times or no longer matches what its source accepts as a call. It waits for a person.
_Avoid_: dropped, abandoned

**Run log**:
The warehouse's record of every run and its outcome.
_Avoid_: run history, audit log

### Transformation

**Mart**:
A dbt model that holds one kind of fact for every chain and asset it covers, built for many questions, not one.
_Avoid_: report table, output

**Pipeline**:
The marts in one `models/marts/<pipeline>/` folder and everything upstream of them, run as one Dagster job on one schedule.
_Avoid_: DAG, workflow

### Answers

**Answer**:
A folder in `answers/` that holds one question, its `analyses/` (and optional `macros/`), how it was counted, the result and its reports.
_Avoid_: study, question folder

**Input**:
One kind of data an answer needs, read either as state or as history.

**State**:
Values that a view function or RPC method returns at one block.
_Avoid_: snapshot

**History**:
Events, transfers or traces over a range of blocks, rebuilt into values in dbt.
_Avoid_: backfill (that is the run that loads history)

**Coverage**:
The blocks a history source has loaded, from its START_BLOCK to the cursor Pipes keeps, for the addresses in its addresses.json.
_Avoid_: backfill range, sync range

**Analysis**:
A dbt analysis that selects one result from marts for one answer. Its first row and column can be the answer's value.
_Avoid_: query, report

**Check**:
A test that `bj answer` runs on an answer's inputs before the answer ships. It passes or fails.
_Avoid_: validation

### Factory

The factory is the set of GitHub Actions runs that turn a ticket into a PR: an analysis ticket into a pipeline, a core ticket into a change to the repo's own code. Its design is ADR 0001 and ADR 0002; its contract is `docs/agents/factory.md`. The bare word **run** stays the source's, above.

**Ticket**:
A GitHub issue the factory works on: an analysis ticket, filed through the Analysis form, or a core ticket. Its labels say which factory run comes next.
_Avoid_: issue (when speaking of the factory), task, job

**Core ticket**:
A ticket that asks for a change to the repo's own code, not for an analysis. Its kind label says which kind: bug, set by the Bug form, or refactor, set by the Refactor form. It carries exactly one.
_Avoid_: dev ticket, code ticket

**Scope run**:
The factory run that reads a ticket and posts the scope comment. For an analysis ticket it picks an eval window and computes the reference from an oracle. For a bug ticket it reproduces the bug as the proof. For a refactor ticket it names the existing tests that make the proof. It writes nothing in the repo.
_Avoid_: triage run, planning run

**Build run**:
The factory run that does what a scoped ticket asks and opens a draft PR. For an analysis ticket it drives the bj skill to build the pipeline and verifies it against the reference on the eval window. For a bug ticket it fixes the bug until the proof passes. For a refactor ticket it changes the code's shape and keeps the proof passing.
_Avoid_: implementer run, agent run

**Oracle**:
Where a scope run gets the reference from. Independent of Portal when it can be: a protocol's API, Dune or a block-pinned RPC read. Portal MCP is the declared fallback.
_Avoid_: ground truth source, baseline

**Reference**:
The rows a scope run got from the oracle for the eval window, which the build run's pipeline must reproduce within tolerance. Ships as `answers/<slug>/reference.csv`, named by the `reference` key in `question.yaml`; `bj answer --eval` compares it with the analysis the key names.
_Avoid_: expected data, golden data, fixture

**Eval window**:
The day or few thousand blocks a scope run picks, small enough to load on a runner in minutes. The build run verifies on it; the full window runs on the operator's warehouse after the merge.
_Avoid_: sample, test range

**Proof**:
What a core ticket's build run must match, as its scope run set it. For a bug ticket, the failing test the scope run writes: the build run must make it pass without changing it, so it fails on the branch's base, passes on the branch, and ships byte for byte. For a refactor ticket, the existing tests the scope run names: they pass on the branch's base and must pass on the branch. It stands where the reference stands for an analysis ticket.
_Avoid_: repro, regression test (for the scoped test itself)

**Scope comment**:
The one comment a scope run posts: a marker, prose for the human and a `yaml` block, then a `csv` block with the reference for an analysis ticket, or a `diff` block with the proof for a bug ticket. A refactor ticket's has no second block, since its proof tests are on the base already. The build run reads the newest one by machine.
_Avoid_: scope report, plan comment
