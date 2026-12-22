# question.yaml

`answers/<slug>/question.yaml` says what an answer counts, over which data. `bj answer` reads it and refuses a key it does not know.

| Key | Required | What it holds |
|---|---|---|
| `question` | yes | The user's question, in their words. |
| `asked` | no | The date the user asked, `YYYY-MM-DD`. Resolve "last month" or "now" against it. |
| `definitions` | no | Each word that could be counted two ways, mapped to the reading you used. |
| `alternatives` | no | Readings you passed over that would change the number. |
| `window` | no | Record `from`, `to` and the blocks from `bj blocks`. Set `chain` and `blocks: [from, to]` for one chain or map each chain to its blocks. For separate periods a chain can take an ordered list of non-overlapping inclusive pairs, such as `[[100, 119], [180, 199]]`. History inputs need coverage for each pair on their chain. Read the blocks with `{{ in_window('block_number', '<chain>') }}`. Only a single pair supports `window_start` and `window_end`. Use `at: latest` for a question about now. |
| `eval_window` | no | A slice of `window` in the same shape, for a check that loads less. `bj answer <slug> --eval` writes `eval/answer.json` and `eval/results/`, leaving the full answer intact; its JSON says `eval: true`. Record an evaluation check with `bj check <slug> --eval ...`. A factory build puts its eval window here. |
| `inputs` | no | One entry per kind of data: `name`, `strategy` (`state` or `history`), and the `mart` that holds it. A history input names its `source` as `<chain>.<table>`, and may narrow it with `filter`, keyed like the source's `addresses.json`, with every address quoted. Name every key the load restricts: the check reads this filter and the warehouse's records, never the source's file. `bj answer` checks coverage for it. A named input's `name` is how an analysis reads its `filter`: `where f.wallet in {{ input_values('wallet_fills', 'wallets') }}` prints `('0x...', '0x...')`, with hex values in lowercase. Two inputs that both have a `filter` may not share a name, and a value may not hold `'`, `\` or, in a hex value, whitespace; `bj questions --check` refuses them. With `window.scope: loaded`, `bj answer` lists the input's recorded loads and fails when a filter narrowed one; set `allow_narrowed: true` when the question is about whatever is loaded and its definitions say so. `allow_narrowed` has an effect only when `window.scope` is `loaded`. |
| `marts` | no | The marts the analyses read. |
| `analyses` | no | The dbt analyses to run, headline first. Defaults to `[headline]`. |
| `reference` | no | The rows a correct answer must return, kept outside dbt so a model bug cannot also bend its own test. Keys: `analysis` (one of `analyses`), `key` (the columns that name a row), `value` (the column that holds the number), `tolerance` (`kind: absolute` or `relative`, and `value`, zero or more) and `oracle` (optional text that says where the rows come from, such as a public query ID). It needs `eval_window`, and `answers/<slug>/reference.csv`, a header row with the `key` and `value` columns and one row per key in the eval window, which git tracks. `bj answer <slug> --eval` compares the analysis's rows with the file and records `reference_match`: it fails on a key in only one side, a key twice, or a value off by more than the tolerance. Rows match by key whatever their order, and a missing or empty value matches only another one. A full run does not check it. Never edit a reference row or widen the tolerance to make the check pass. |

A question about now, answered from an existing mart:

```yaml
question: How much ETH do the tracked wallets hold right now?
asked: 2026-11-04
definitions:
  tracked wallets: The wallets in ingestion/sources/evm-eth-balances/chains/ethereum/addresses.json
  right now: Each wallet's latest balance reading
window:
  chain: ethereum
  at: latest
inputs:
  - name: eth_balances
    strategy: state
    mart: latest_balances
marts: [latest_balances]
analyses: [headline, by_wallet]
```

A question over a past month that needs history, which `bj` cannot load yet:

```yaml
question: How many wallets bought PEPE on Ethereum last month?
asked: 2026-11-04
definitions:
  bought: Sent a DEX swap whose output token is PEPE
  wallet: The address that signed the swap transaction
alternatives:
  - Count swap recipients, not senders
  - Count every wallet that received PEPE, swap or not
window:
  chain: ethereum
  from: 2026-10-01
  to: 2026-11-01
  blocks: [26093738, 26316188]
inputs:
  - name: pepe_pools
    strategy: history
    protocol: uniswap
    events: [v2.PairCreated, v3.PoolCreated]
    filter: {token: [PEPE]}
    blocks: from_deployment
  - name: pepe_swaps
    strategy: history
    protocol: uniswap
    events: [v2.Swap, v3.Swap]
    filter: {contracts: [pepe_pools]}
    blocks: window
marts: [dex_trades]
```
