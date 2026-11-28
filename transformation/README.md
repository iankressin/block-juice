# Transformation

dbt models that read each source's raw table and build the marts consultants query.

Ethereum hex addresses are lowercased in staging. Solana and Bitcoin addresses are kept as-is because they are case-sensitive (base58).

## Subdirectories & Boundaries

- models: [./models/README.md](./models/README.md) - The three layers: [staging](./models/staging/README.md), [intermediate](./models/intermediate/README.md) and [marts](./models/marts/README.md).
- macros: [./macros/README.md](./macros/README.md) - The analysis window (`in_window`), token scope, the test helper `erc20_balance_pairs`, `fact_config` with the `reconcile` strategy for fact marts, and `index_state_readings` for raw-table indexes.
- analyses: [../answers/README.md](../answers/README.md) - One SQL file per query a question runs. They live in `answers/<slug>/analyses/`, outside this project, and dbt reads one answer's folder at a time.
- benchmarks: [./benchmarks/README.md](./benchmarks/README.md) - `facts.py` and `state_models.py`, run by hand against a throwaway database or temporary relations.
- `seeds/` (CSV seeds) and `tests/` (singular tests) hold no models of their own.

## Invariants

- Raw tables live in `RAW_SCHEMA` (`raw`); every model builds in `DBT_SCHEMA` (`analytics`). dbt reads both from the environment, and falls back to those defaults when they are unset: `DBT_SCHEMA` in `profiles.yml`, `RAW_SCHEMA` in each staging `_*__sources.yml`. The `WAREHOUSE_*` settings have no defaults.
- Staging builds views and marts build tables (`dbt_project.yml`). Intermediate models build views by default (`intermediate: +materialized: view`), except four Polymarket models that build tables with `config(materialized='table')`: `int_polygon_polymarket_ctf_conditions`, `int_polygon_polymarket_ctf_exchange_v2_orders`, `int_polygon_polymarket_ctf_position_changes` and `int_polymarket_wallet_ledger` ([intermediate/polymarket](models/intermediate/polymarket/README.md)).

## Verification

- `set -a && . ./.env && set +a && uv run --project orchestration dbt parse --project-dir transformation --profiles-dir transformation`
- After touching an analysis or a `question.yaml`: `uv run --project orchestration bj questions --check`.
- With a warehouse up: `uv run --project orchestration bj run <pipeline> --select <model>`, which also runs the model's tests.
- After adding or changing a model: `uv run --project orchestration python transformation/planted_bugs.py --changed-since origin/main`, which fails when no unit test catches a bug planted in it. CI runs it on every pull request ([docs/planted-bugs.md](../docs/planted-bugs.md)).

## Adding a chain

`bj new-source` already scaffolds a dbt sources YAML of its own, `_<source>__<table>__sources.yml`, and a staging model that selects `id`, `data` and `_loaded_at` from that source, then regenerates `ingestion/sources.json`, which Dagster builds its `SOURCES` from. See `orchestration/pipeline/cli/new_source.py`. It does not add the chain to a mart. Nothing needs scheduling: the mart's folder is already a pipeline.

The remaining steps, by hand:

1. Add `int_<chain>_balances.sql` and its contract YAML, copied from an existing chain in `models/intermediate/balances/`. The contract names any missing or mistyped column at build time.
2. Add a `union all` branch for that model in `models/marts/balances/latest_balances.sql`.
3. Add the chain to the `accepted_values` of `chain` in `models/marts/balances/_balances__models.yml`.
