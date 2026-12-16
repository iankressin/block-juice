# Maintainability refactors

*   **Status:** Proposed
*   **Baseline:** `main` @ `de9035f`
*   **Date:** 2026-11-30

---

## Overview

This review answers one question from the maintainers' side: which refactors keep the exact same features and invariants while making BlockJuice far simpler to maintain and far easier to extend?

The codebase already has strong architectural boundaries: sources extract and load raw records only, dbt owns rules and joins, Dagster derives its assets from `ingestion/sources.json` and `models/marts/`, answers record full provenance, and tests run without network access. Recent work (`#98`–`#109`) removed several shared manual lists.

Today's maintenance cost sits on five structural fault lines:

1.  Python re-implements TypeScript's `.env`, JavaScript `Number()`, and provenance logic.
2.  `orchestration/pipeline/cli/` and `orchestration/pipeline/analysis/` stopped halfway through an extraction and depend on each other backwards.
3.  The 25 source packages repeat stream, REST, and balance plumbing instead of calling builders in `@ingestion/lib`.
4.  The factory duplicates 2,162 lines across four GitHub Actions files and splits `.github/factory/factory.py` into parallel halves.
5.  Multi-chain dbt models copy SQL verbatim per chain, Polymarket packs 44 unit tests into one 1,776-line YAML file, and two question-parameterization mechanisms still live side by side.

Every refactor below preserves existing CLI flags, exit codes, Dagster asset keys, dbt model names, warehouse schemas, and answer provenance guarantees.

---

## Tier 1: Highest-leverage refactors

### 1. Remove Python's mirror of TypeScript settings and provenance

#### Where

*   `orchestration/pipeline/source_config.py` (37 LOC)
*   `orchestration/pipeline/cli/coverage.py` (`parse_start_block`, `start_block`, `address_filter`, `configuration`, ~115 LOC)
*   `orchestration/pipeline/warehouse.py` (`read_configuration_cursor`)
*   `ingestion/lib/src/env.ts` (103 LOC) and `ingestion/lib/src/warehouse/provenance.ts` (124 LOC)

#### What hurts today

To look up a stream source's cursor in `raw._source_configurations`, Python mirrors Node and TypeScript edge cases by hand:

*   `source_config.py` re-implements `dotenv` 18's grammar, including ECMAScript whitespace codepoints (`JS_WHITESPACE`).
*   `cli/coverage.py:256-278` re-implements JavaScript's `Number()` coercion (`0x`/`0o`/`0b`, scientific notation, `2**53 - 1`, whitespace-only becoming `0.0`) to match Zod's `z.coerce.number()`.
*   `cli/coverage.py:304-334` rebuilds `streamProvenance()` field by field — including `version = 2` for `POOLS_START_BLOCK`, `sha256(PORTAL_URL)`, sorted filter lists, and `SOURCE_BACKFILL_ID` — so Postgres matches `config = %s::jsonb`.

Every new stream setting, load-scope rule, or `dotenv`/Zod upgrade has to be mirrored across two languages and proved again in ~700 LOC of parity tests (`test_cli_coverage.py`, `test_source_config.py`).

#### Refactor

1.  **Split declarative dataset settings from secrets and runtime overrides.** Store non-secret dataset parameters (`startBlock`, `poolsStartBlock`, `portalDataset`, and filters/addresses) in typed JSON per chain and per load scope (`config.json` alongside `addresses.json`, or one unified `source.json`). Keep `.env` strictly for secrets and operator overrides (`PORTAL_API_KEY`, `END_BLOCK`, `MAX_BLOCKS_PER_RUN`, RPC URLs). Both TypeScript and Python read typed JSON with `JSON.parse` and `json.loads`, which deletes `source_config.py` and `parse_start_block`.
2.  **Record `scope` (nullable `text`) in `raw._source_configurations`** alongside `fingerprint` and `config`, and include each source's resolved defaults in `ingestion/sources.json`.
    *(If `.env.example` must stay the format for declarative settings, expose one `resolve-config` command from `ingestion/lib` so TypeScript remains the sole parser — never maintain a second Node `.env` and JS `Number()` parser in Python.)*

#### Payoff

Removes the most fragile cross-language contract in the repo. Adding a new stream provenance field or load-scope rule becomes a single-language change.

---

### 2. Finish untangling `orchestration/pipeline/cli/` and `orchestration/pipeline/analysis/`

#### Where

*   `orchestration/pipeline/cli/answer.py` (433 LOC)
*   `orchestration/pipeline/cli/coverage.py` (384 LOC)
*   `orchestration/pipeline/cli/question.py` (5 LOC shim)
*   `orchestration/pipeline/answer_artifacts.py` (59 LOC)
*   `orchestration/pipeline/analysis/` (11 files, ~1,400 LOC)
*   `orchestration/tests/test_cli_answer.py` (886 LOC) and `test_cli_coverage.py` (631 LOC)

#### What hurts today

The move from `cli/answer.py` into `pipeline/analysis/` stopped midway and left the dependency graph inverted:

*   8 of 11 files in `pipeline/analysis/`, plus `pipeline/sources.py` and `pipeline/demo.py`, import `pipeline.cli` (for `BadInput`, `require_env`, `utc_iso`, or `cli.question`). `analysis/runner.py` imports `WindowKey` from `cli/question.py`, which just re-exports `analysis/specification.py`.
*   `cli/answer.py:430-433` ends with `run_analysis(sys.modules[__name__], repo_root, slug, window_key)`, handing the entire CLI module as an untyped 23-attribute `api` parameter into `analysis/runner.py`. That exists mainly to keep 23 `monkeypatch.setattr` calls in `test_cli_answer.py` and 28 in `test_cli_coverage.py` working.
*   One job ("run, check, and publish an answer") spans 14 files with overlapping helpers:
    *   Question parsing: `specification.py`, `spec.py`, `scope.py`, `cli/question.py`.
    *   Graph and warehouse access: `cli/answer.py::upstream_inputs()` duplicates `analysis/executor.py::ancestors()`; `count_dead_letters()` exists in both `pipeline/warehouse.py` and `analysis/executor.py`; `read_warehouse()` exists in both `cli/answer.py` and `analysis/executor.py`.
    *   Provenance: split between `cli/answer.py::provenance()` and `analysis/provenance.py`.
    *   Publication: split across `cli/answer.py::write_answer()`, `analysis/store.py`, and `pipeline/answer_artifacts.py`.
    *   Coverage: `Coverage` and `read()` live in `cli/coverage.py`, while `stream_inputs()`, `coverage_check()`, `loaded_check()`, and `coverage_var()` live in `cli/answer.py`.
    *   Subprocess wrappers: `dbtRunner()` and error formatting are duplicated across `cli/answer.py`, `cli/run.py`, `pipeline/demo.py`, and `transformation/planted_bugs.py`; `git()` is duplicated in three places.

#### Refactor

Enforce a one-way dependency order (**`core` → `analysis` → `cli`** — nothing outside `cli/` imports `cli/`):

1.  Move shared primitives (`BadInput`, `require_env`, `utc_iso`, `dbt.py`, `git.py`, `warehouse.py`) to the bottom of `pipeline/`.
2.  Merge the 14 answer and coverage files into five deep modules under `pipeline/analysis/`:
    *   `question.py`: merges `specification.py`, `spec.py`, `scope.py`, and `reference.py` (delete `cli/question.py`).
    *   `coverage.py`: moves `Coverage`, `ScopeCoverage`, `read()`, `stream_inputs()`, `coverage_check()`, `loaded_check()`, and `coverage_var()` out of `cli/`.
    *   `checks.py`: holds every answer check (`dbt_tests` and Dagster staleness, `dead_letters`, `freshness` and its policy, `lineage`, `coverage`, `reference`) behind one `Check` interface.
    *   `store.py`: merges `store.py`, `answer_artifacts.py`, `write_answer()`, and `provenance.py`.
    *   `runner.py`: takes a typed `AnalysisDeps` dataclass with four collaborators (`dbt`, `warehouse`, `dagster`, `coverage`) instead of `sys.modules[__name__]`.
3.  Reduce `cli/answer.py` and `cli/coverage.py` to ~30-line CLI wrappers that parse arguments, call `pipeline.analysis`, print output, and return an exit code.
4.  Update tests to pass fake `AnalysisDeps` instead of 51 module-level monkeypatches.

#### Payoff

Removes ~400–500 LOC of wrappers and duplicate helpers. Adding a new check or answer artifact becomes a one-file change, and internal refactors stop breaking test patches.

---

### 3. Add three builders to `@ingestion/lib` to cut source code by 50–70%

#### Where

`ingestion/lib/src/` and `ingestion/sources/*` (25 packages: 14 stream sources = 2,026 non-test LOC; 3 vendor REST sources = 1,175 non-test / 2,604 total LOC; 5 balance sources = 523 non-test LOC)

#### What hurts today

Sources repeat mechanical plumbing instead of declaring only what differs for their chain, protocol, or vendor:

*   **Stream sources (14 of 25 packages):**
    *   All 14 repeat the `PORTAL_URL`/`PORTAL_API_KEY`/`START_BLOCK`/`END_BLOCK` Zod env schema, `finalizedHead(portalClient(...))`, `END_BLOCK` clamping, and `evmPortalStream(...)` setup.
    *   All 14 multi-chain `evm-*` packages repeat `export const chainName = z.string().regex(...)` and an identical 5-line `src/index.ts`.
    *   6 stream sources repeat `transactionRecord` (`id: "tx:" + hash`, `kind: "transaction"`).
    *   `evm-uniswap-v2/src/source.ts` (214 LOC) and `evm-uniswap-v3/src/source.ts` (180 LOC) are **97.14% identical**. Only the factory addresses, deployed blocks, event names, and ABIs differ.
    *   Only 2 of 14 stream sources (`evm-erc20-transfers`, `evm-wallet-transactions`) support load scopes (`SOURCE_SCOPE`), because each source must manually call `settingsFolder(chain)` and `run/index.ts:121` enforces opt-in with a path substring check (`/${path}.includes('/scopes/${SOURCE_SCOPE}/')`).
*   **Vendor REST sources (3 packages, ~850–890 LOC each):**
    *   `binance-candles/src/binance.ts`, `coinbase-candles/src/coinbase.ts`, and `polymarket-markets/src/gamma.ts` each copy-paste `Clock`/`systemClock`, `parseJson`, `AbortSignal.timeout`, `observedFetch`, `observeDelay`, URL query assembly, Zod reply parsing, and rate pacing (`waitForRate` in `coinbase.ts` and `gamma.ts` are identical).
    *   Hand-rolling retries per source caused real drift against `ingestion/CLAUDE.md`: `gamma.ts` retries 429, 5xx, timeouts, and dropped connections; `coinbase.ts` retries 429 only; `binance.ts` **does not retry at all**; and **none of the three parses `Retry-After`**, even though `ingestion/CLAUDE.md` requires it.
    *   `binance-candles/src/candles.ts` and `coinbase-candles/src/candles.ts` are 56% identical (`tokensFile`, `windowSpan`, `iterateWindowCalls`, closed-candle filtering, `fetchWindows`), and their `source.ts` files are 72% identical.
*   **Balance sources (5 packages):**
    *   `evm-eth-balances` vs `evm-erc20-balances` (`source.ts` 88% identical) and `solana-sol-balances` vs `solana-spl-balances` (`source.ts` 83% identical) repeat the same `readJson` → address check → `Set` → `fresh()` → `callBatches` loop.

#### Refactor

Grow `@ingestion/lib` while keeping the `Source` and `StreamSource` contracts unchanged:

1.  **Add EVM stream builders to `@ingestion/lib/evm`:** `portalEnv()`, `chainName`, `transactionRecord()`, `defineEvmLogStream()`, and `defineEvmFactoryStream()`. Factory-based sources (`evm-uniswap-v2`, `evm-uniswap-v3`, and any future Sushi/Aerodrome/Curve source) shrink from ~200 LOC to a ~25–35 LOC declaration.
2.  **Inject `settingsDir` (or `readSettingsJson(file)`) from `runSource` into `stream(env, ctx)` and `extract(env, retry, ctx)`.** `lib/src/env.ts` resolves `chains/<chain>/` and `scopes/<SOURCE_SCOPE>/` in one place, so all 14 stream sources gain load-scope support automatically and `run/index.ts` drops its path-substring check.
3.  **Add `@ingestion/lib/rest` (`createRestClient`, `Clock`, `systemClock`, `parseRetryAfter`, rate limiter, HTTPS API-key guard) plus a shared candle-window helper.** Fixes the missing retries in Binance and Coinbase and missing `Retry-After` across all three vendor sources in one tested module.
4.  **Standardize source exports (`export const source` or `export const forChain`) and provide one runner CLI (`ingestion/lib/src/cli.ts`).** Removes 25 boilerplate `src/index.ts` files and removes duck-typed export scanning from `ingestion/scripts/generate-sources-json.ts`.

#### Payoff

Cuts ~2,000–3,000 LOC across `ingestion/sources/`, closes real retry and `Retry-After` gaps, enables load scopes on every stream source, and turns a new EVM event source, factory DEX, or vendor REST source from a 200–400 LOC copy into a 30–60 LOC declaration.

---

### 4. Unify the duplicated factory GitHub Actions and `factory.py`

#### Where

*   `.github/workflows/factory-scope.yml` (289 LOC) vs `factory-core-scope.yml` (368 LOC) — 13 of 14 steps match (75% similarity)
*   `.github/workflows/factory-build.yml` (703 LOC) vs `factory-core-build.yml` (802 LOC) — 24 of 30 steps match (353 of 488 unique lines shared)
*   `.github/factory/factory.py` (1,060 LOC) and `.github/factory/scores.py` (304 LOC)

#### What hurts today

Adding bug tickets (`#109`) cloned the analysis factory into two parallel GitHub Actions files and added parallel halves inside `factory.py` (`check`/`core_check`, `comment`/`core_comment`, `extract`/`core_extract`, `scope_errors`/`core_scope_errors`).

*   Every security or harness fix (such as `#107` owner-only labels, claim races, secret scrubbing, or setup changes) must be applied in four files.
*   Drift has already started: `.github/factory/scores.py:24` still hardcodes only `Factory build` and `Factory scope`, so core-ticket runs disappear from scoring.
*   `factory.py` maintains its own CSV tolerance check (`reference_differences`) beside `orchestration/pipeline/analysis/reference.py`.
*   `docs/designs/factory-core-tickets.md` plans two more ticket kinds (`enhancement` and `refactor`). Extending the current copy-paste layout would add another ~1,000+ lines of duplicated YAML and `factory.py` branches.

#### Refactor

1.  **Extract shared composite actions or two reusable workflows (`_factory-scope.yml`, `_factory-build.yml`) parameterized by ticket kind.** Share claim, checkout/warehouse setup, agent invocation, secret scrubbing, patch safety checks, and PR publishing while preserving the trust boundary (`verify` always runs default-branch glue).
2.  **Split `factory.py` into a small package under `.github/factory/` with a `TicketKind` strategy:** `common.py` (ticket text, fenced blocks, patch guards, scrubbing) plus one module per kind (`analysis_kind.py`, `bug_kind.py`, and later `enhancement_kind.py` / `refactor_kind.py`). Reuse the CSV comparator from `pipeline/analysis/reference.py`, and drive `scores.py` from the same workflow registry.

#### Payoff

Shrinks factory workflow YAML by ~65% (~2,162 → ~750 LOC), stops 4-way fix drift, brings `scores.py` back in sync, and makes adding `enhancement` and `refactor` tickets ~100 LOC each.

---

### 5. Templatize multi-chain dbt SQL, split Polymarket unit-test YAMLs, and retire `var('token')`

#### Where

*   `transformation/models/staging/` and `transformation/models/intermediate/`
*   `transformation/models/intermediate/polymarket/_int_polymarket__models.yml` (1,776 LOC) and `marts/polymarket/_polymarket__models.yml` (734 LOC)
*   `transformation/dbt_project.yml` (`vars.token`), `transformation/macros/token_transfers.sql` (28 LOC), and `orchestration/pipeline/analysis/scope.py` (52 LOC)
*   `transformation/macros/reconcile.sql` (147 LOC)

#### What hurts today

1.  **Near-identical SQL copied per chain:**
    *   Staging views are 95–99% identical across chains: `chainlink_price_feeds` (99% × 3), `erc20_transfers` (95–98% × 3), `erc20_metadata` (97% × 3), `address_code` (97% × 2), plus 5 log-transaction staging views (with naming drift: `*_transactions` vs `stg_polygon__polymarket_ctf_exchange_v2_txs`).
    *   Intermediate models are 87–98% identical across chains: `int_*_chainlink_prices` (98% × 3), `int_*_erc20_transfers` (94% × 3), `int_*_erc20_metadata` (92% × 3), `int_*_address_code` (87% × 2).
    *   Adding one EVM chain copies 8 SQL files, 4 YAML blocks, 4 mart `union all` branches, and an entry in `macros/index_state_readings.sql`.
2.  **Monolithic unit-test YAML:** `_int_polymarket__models.yml` holds 373 lines of schema plus **1,403 lines across 44 unit tests** for 8 models in one file.
3.  **Two question-parameterization paths:** 10 answers use `in_window()` and `input_values()`, while 4 older `token-*` answers still use `var('token')`, `macros/token_transfers.sql`, `analysis/scope.py`, and **hardcoded UNI addresses and block ranges in `transformation/dbt_project.yml:15-21`** (breaking the repo's token-agnostic rule and forcing authors to repeat tokens and blocks three times in `question.yaml`).
4.  **Half-adopted `reconcile.sql` (147 LOC):** Only 3 of 25 marts (`oracle_prices`, `token_prices`, `erc20_transfers`) use `fact_config`, and `reconcile_config` has zero callers.

#### Refactor

Every dbt model name, Dagster asset key, and `test_definitions.py` check stays unchanged:

1.  **Extract shared macros for multi-chain staging and intermediate models.** Each per-chain SQL file becomes a one-line call — for example, `{{ stg_evm_chainlink_price_feeds('base') }}` and `{{ int_chainlink_prices('base') }}` — plus a small `union_models(names, columns)` macro for multi-chain marts. Update `transformation/planted_bugs.py` so macro-backed models mutate the macro body once rather than three copies.
2.  **Split unit tests into per-model `_<model>__unit_tests.yml` files and use dbt's `format: csv` for wide rows.** Turns the 1,776-line Polymarket YAML into compact 40–100 line files per model.
3.  **Migrate the four `token-*` answers onto `in_window()` and `input_values()`.** Deletes `macros/token_transfers.sql`, removes hardcoded UNI addresses from `dbt_project.yml`, and deletes `orchestration/pipeline/analysis/scope.py` and `parameter_scope` handling in `specification.py`.
4.  **Decide once on `macros/reconcile.sql`.** Either adopt `fact_config` across the large fact marts (`dex_trades`, `polymarket_*`, `wallet_transactions`, `bridge_transfers`), or delete the 147-line custom incremental `MERGE` strategy if full `table` builds won.

#### Payoff

Adding a chain drops from copying ~80+ lines of drift-prone SQL to one-line model stubs. Question authoring and check code drop to a single parameterization model.

---

## Tier 2: High-ROI cross-cutting simplifications

### 6. One registry for chains and protocol contracts (`catalog/`)

*   **Today:** Chain IDs and SQD Portal datasets are repeated across `ingestion/lib/src/env.ts:98` (`chainId`), `orchestration/pipeline/cli/blocks.py:17` (`CHAINS`), `infra/erpc/erpc.yaml`, and 27 `.env.example` / `source.ts` files. Protocol addresses and deployed blocks live in `catalog/protocols/*/protocol.yaml`, yet 5 sources (`evm-uniswap-v2/v3/v4`, `evm-op-standard-bridge`, `evm-cow-ethflow`) hardcode those same `0x...` addresses again in TypeScript.
*   **Refactor:** Add `catalog/chains.json` (`chainId`, `portalDataset`) consumed by `ingestion/lib`, `cli/blocks.py`, `cli/coverage.py`, and `cli/new_source.py`. Let protocol sources read addresses and deployed blocks from `catalog/protocols/<name>/` just as they already import `catalog/protocols/<name>/abis/*.json`.
*   **Payoff:** Adding a chain or enabling a protocol on another chain becomes a data edit in `catalog/`.

### 7. Archetype-based `bj new-source` plus `--add-chain` (`cli/new_source.py`)

*   **Today:** `cli/new_source.py` (213 LOC) clones a live source with `shutil.copytree` and edits it with brittle `replace_once(..., 'name: "..."', ...)` string replacements, leaving the author to delete the copied domain code and tests. It refuses to add a chain to an existing multi-chain source.
*   **Refactor:** Build on Refactors #3, #5, and #6: replace live-source cloning with three small templates (`evm-stream`, `rpc-call`, `rest-api`) using `@ingestion/lib`'s builders, and add `bj new-source --add-chain <chain> <package>` to scaffold `chains/<chain>/`, the one-line dbt staging/intermediate stubs, and `ingestion/sources.json` in one command.

### 8. One structured document model for reports (`cli/report.py` and `cli/gdoc.py`)

*   **Today:** `cli/report.py` (503 LOC, backed by 921 LOC in `test_cli_report.py`) is the largest module in `orchestration/pipeline/`. `write_xlsx`, `write_pdf`, and `write_docx` each assemble the same seven report sections separately, and `report.py` maintains a 130-line hand-rolled `HTMLParser` (`DocxMarkdown`) to turn Markdown → HTML → `python-docx` runs. Adding one new report section requires editing and testing three renderers.
*   **Refactor:** Build one format-agnostic `ReportDocument` (six block types: `Heading`, `Meta`, `Markdown`, `Definitions`, `Table`, `KeyValues`) once from `Report`, split renderers into `pipeline/reports/{model,xlsx,pdf,docx,gdoc}.py`, and parse Markdown directly into an AST (`markdown-it-py` or `mistune`) instead of Markdown → HTML → custom `HTMLParser`.

### 9. Targeted operational cleanups

*   **Reuse warehouse connections and centralize raw metadata DDL:** `pipeline/warehouse.py` opens and closes a new Postgres connection on every call. `cli/coverage.py::read()` opens `3 + N_scopes` connections per stream source (~45+ sequential connections for `bj coverage`), and every call runs `select to_regclass(...)` because six `raw._*` tables are lazily created across four TypeScript files while `ops.*` lives in `infra/postgres/ops.sql`. Accept an optional open connection/cursor in `warehouse.py`, and collect `raw._*` DDL into one initializer.
*   **Derive `cli/doctor.py` checks instead of hardcoding:** `doctor.py` (290 LOC) copies `OPTIONAL_KEYS`, `COMPOSE_PORTS`, and `HEALTH` from `infra/docker-compose.yml` and source env schemas. Read compose defaults and `sources.json` directly so `bj doctor` stays in sync.
*   **Automate or drop the 81 three-line `CLAUDE.md` stubs:** 81 of 85 `CLAUDE.md` files are identical 3-line `@README.md` imports. If they stay for Claude Code folder auto-import, generate and check them with a small script rather than hand-authoring stubs on every new folder.
*   **Plan exit from the 406-line `@subsquid/pipes` patch:** `ingestion/patches/@subsquid__pipes@1.0.0-beta.11.patch` (adding HyperCore `replica_cmds`) pins the repo to `1.0.0-beta.11`. Upstream it or isolate HyperCore's query builder in `@ingestion/lib/hypercore` before the next Pipes upgrade.

---

## Recommended order

| Step | Refactor | Why first |
| --- | --- | --- |
| 1 | **#3 `@ingestion/lib` builders + `settingsDir` injection** | Immediately cuts source boilerplate, fixes Binance/Coinbase/`Retry-After` gaps, and enables load scopes on every stream source. |
| 2 | **#6 `catalog/chains.json` + #1 remove Python JS/dotenv mirror** | Replaces `source_config.py`, `parse_start_block`, and 27 hardcoded Portal URLs with one contract before touching `cli/coverage.py`. |
| 3 | **#2 untangle `pipeline/cli/` ↔ `pipeline/analysis/`** | With coverage config simplified, collapsing the 14 answer/coverage files and removing `sys.modules[__name__]` + 51 monkeypatches is clean and mechanical. |
| 4 | **#5 dbt multi-chain macros + split unit-test YAMLs + retire `var('token')`** | Deletes `scope.py` and hardcoded UNI vars right after #2, and shrinks new-chain dbt work to one-line stubs. |
| 5 | **#4 reusable factory workflows + `TicketKind` strategy** | Independent of ELT code; do before building `enhancement` and `refactor` core tickets so you do not duplicate another ~1,100 lines of YAML. |
| 6 | **#7 `bj new-source` archetypes + #8 `ReportDocument` + #9 cleanups** | Builds on #1–#5 so scaffolding sources/chains and extending reports take minutes. |

## What to keep as it is

These parts are already load-bearing and clean — do not disturb them:

*   The raw JSONB + dbt SQL split (sources extract and load only).
*   Dagster linking assets by `(name, table)` from `ingestion/sources.json`, and deriving `PIPELINES` from `models/marts/<pipeline>/`.
*   `ops.pipeline_runs` tying ingestion runs and dbt invocations by Dagster run id.
*   Zero-network test harnesses (PGlite warehouse, fake Portal, stub pipelines) and `transformation/planted_bugs.py`.
