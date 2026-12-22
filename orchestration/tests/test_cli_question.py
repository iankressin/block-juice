import re
from decimal import Decimal

import pytest

from pipeline.cli import BadInput, main
from pipeline.analysis.reference import Reference
from pipeline.analysis.specification import input_filters
from pipeline.cli.question import Question, SourceInput, load_question

USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


def write_question(root, slug, text):
    folder = root / "answers" / slug
    folder.mkdir(parents=True)
    (folder / "question.yaml").write_text(text)


def test_reads_every_key(tmp_path):
    write_question(
        tmp_path,
        "eth-holders",
        """
question: How many wallets hold ETH?
asked: 2026-11-04
definitions:
  holder: A wallet with a balance above zero.
alternatives: [Count wallets with any asset]
window: {from: 2026-10-01, to: 2026-11-01}
inputs: [{wallets: addresses.json}]
marts: [latest_balances]
analyses: [eth_holders, eth_holders_by_day]
""",
    )
    question = load_question(tmp_path, "eth-holders")
    assert question.asked == "2026-11-04"
    assert question.definitions == {"holder": "A wallet with a balance above zero."}
    assert question.alternatives == ("Count wallets with any asset",)
    assert question.inputs == ({"wallets": "addresses.json"},)
    assert question.marts == ("latest_balances",)
    assert question.analyses == ("eth_holders", "eth_holders_by_day")


def test_analyses_default_to_the_headline(tmp_path):
    write_question(tmp_path, "eth-holders", "question: How many?\n")
    assert load_question(tmp_path, "eth-holders") == Question(
        slug="eth-holders",
        question="How many?",
        asked=None,
        definitions={},
        alternatives=(),
        window={},
        inputs=(),
        marts=(),
        analyses=("headline",),
    )


def test_reads_the_block_range_and_the_inputs_that_name_a_source(tmp_path):
    write_question(
        tmp_path,
        "usdc-flows",
        f"""
question: How much USDC moved?
window: {{chain: ethereum, blocks: [26316189, 26340000]}}
inputs:
  - {{name: transfers, strategy: history, source: ethereum.erc20_transfers, filter: {{tokens: ["{USDC}"]}}}}
  - {{name: everything, source: ethereum.erc20_transfers}}
  - {{name: pools, strategy: history, filter: {{token: [PEPE]}}}}
""",
    )
    question = load_question(tmp_path, "usdc-flows")
    assert question.blocks == {"ethereum": (26316189, 26340000)}
    assert question.window == {"chain": "ethereum", "blocks": [26316189, 26340000]}
    assert question.sources == (
        SourceInput("ethereum.erc20_transfers", {"tokens": [USDC]}),
        SourceInput("ethereum.erc20_transfers", {}),
    )


def test_reads_a_block_range_for_each_chain(tmp_path):
    write_question(tmp_path, "q", "question: q\nwindow: {blocks: {ethereum: [26316189, 26340000], base: [53350927, 53394126]}}\n")
    assert load_question(tmp_path, "q").blocks == {"ethereum": (26316189, 26340000), "base": (53350927, 53394126)}


def test_disjoint_ranges_preserve_the_gap_and_the_eval_slice(tmp_path):
    write_question(tmp_path, "q", """question: q
window: {chain: hypercore, blocks: [[10, 20], [30, 40]]}
eval_window: {chain: hypercore, blocks: [36, 40]}
""")
    assert load_question(tmp_path, "q").blocks == {"hypercore": ((10, 20), (30, 40))}
    assert load_question(tmp_path, "q", "eval_window").blocks == {"hypercore": (36, 40)}


@pytest.mark.parametrize("spans", ["[]", "[[10, 20], [20, 30]]", "[[30, 40], [10, 20]]",
                                    "[[0, 1], [3, 2]]", "[[0, 1], 3]", "[[false, 2], [5, 8]]"])
def test_disjoint_ranges_must_be_ordered_and_cannot_overlap(tmp_path, spans):
    write_question(tmp_path, "q", f"question: q\nwindow: {{chain: hypercore, blocks: {spans}}}\n")
    with pytest.raises(BadInput, match="window.blocks"):
        load_question(tmp_path, "q")


def test_one_block_range_needs_the_chain_it_is_on(tmp_path):
    write_question(tmp_path, "q", "question: q\nwindow: {blocks: [100, 200]}\n")
    with pytest.raises(BadInput, match=re.escape("'window.blocks' as [from, to] needs 'window.chain'")):
        load_question(tmp_path, "q")


def test_unknown_key_names_it_and_lists_the_allowed_keys(tmp_path):
    write_question(tmp_path, "q", "question: How many?\nanswer: 3\n")
    with pytest.raises(BadInput) as raised:
        load_question(tmp_path, "q")
    assert "unknown key 'answer'" in str(raised.value)
    assert "allowed keys: question, asked, definitions, alternatives, window, eval_window, inputs, marts, analyses" in str(raised.value)


@pytest.mark.parametrize(
    "text, key",
    [
        ("question: 3\n", "question"),
        ("question: q\ndefinitions: [a, b]\n", "definitions"),
        ("question: q\ndefinitions: {a: 1}\n", "definitions"),
        ("question: q\nalternatives: one\n", "alternatives"),
        ("question: q\nwindow: [2026]\n", "window"),
        ("question: q\ninputs: [a]\n", "inputs"),
        ("question: q\nanalyses: []\n", "analyses"),
        ("question: q\nanalyses: [+upstream]\n", "analyses"),
        ("question: q\nasked: [2026]\n", "asked"),
    ],
)
def test_wrong_type_names_the_key(tmp_path, text, key):
    write_question(tmp_path, "q", text)
    with pytest.raises(BadInput, match=f"'{key}' must be"):
        load_question(tmp_path, "q")


@pytest.mark.parametrize(
    "text, key",
    [
        ("window: {blocks: [200, 100]}\n", "window.blocks"),
        ("window: {blocks: [100]}\n", "window.blocks"),
        ("window: {blocks: [100, latest]}\n", "window.blocks"),
        ("window: {blocks: [true, 2]}\n", "window.blocks"),
        ("window: {blocks: [-1, 2]}\n", "window.blocks"),
        ("window: {blocks: {ethereum: [200, 100]}}\n", "window.blocks"),
        ("window: {blocks: {ethereum: 100}}\n", "window.blocks"),
        ("window: {blocks: {Ethereum: [100, 200]}}\n", "window.blocks"),
        ("window: {blocks: {}}\n", "window.blocks"),
        ("window: {chain: [ethereum], blocks: [100, 200]}\n", "window.chain"),
        ("inputs: [{source: erc20_transfers}]\n", "inputs[0].source"),
        ("inputs: [{name: a}, {source: 3}]\n", "inputs[1].source"),
        (f'inputs: [{{source: ethereum.erc20_transfers, filter: {{tokens: "{USDC}"}}}}]\n', "inputs[0].filter"),
        ("inputs: [{source: ethereum.erc20_transfers, filter: [a]}]\n", "inputs[0].filter"),
        ('inputs: [{source: ethereum.erc20_transfers, all_wallets: "true"}]\n', "inputs[0].all_wallets"),
        ("inputs: [{source: ethereum.erc20_transfers, all_wallets: true, filter: {wallets: [one]}}]\n",
         "inputs[0].all_wallets"),
    ],
)
def test_a_wrong_block_range_or_source_input_names_the_key(tmp_path, text, key):
    write_question(tmp_path, "q", "question: q\n" + text)
    with pytest.raises(BadInput, match=re.escape(f"'{key}' must")):
        load_question(tmp_path, "q")


def test_an_unquoted_address_in_a_filter_says_to_quote_it(tmp_path):
    write_question(tmp_path, "q", f"question: q\ninputs: [{{source: ethereum.erc20_transfers, filter: {{tokens: [{USDC}]}}}}]\n")
    with pytest.raises(BadInput, match=re.escape("YAML reads an unquoted 0x... as a number")):
        load_question(tmp_path, "q")


def test_question_is_required(tmp_path):
    write_question(tmp_path, "q", "asked: 2026-11-04\n")
    with pytest.raises(BadInput, match="'question' is required"):
        load_question(tmp_path, "q")


def test_missing_folder_or_file(tmp_path):
    with pytest.raises(BadInput, match="answers/q/ does not exist"):
        load_question(tmp_path, "q")
    (tmp_path / "answers" / "q").mkdir(parents=True)
    with pytest.raises(BadInput, match="question.yaml does not exist"):
        load_question(tmp_path, "q")


def test_bad_slug_exits_2_with_one_line(capsys):
    assert main(["answer", "../etc"]) == 2
    err = capsys.readouterr().err
    assert "slug '../etc' must match" in err
    assert err.count("\n") == 1


TWO_WINDOWS = """question: q
window: {chain: ethereum, from: 2026-08-12, to: 2026-11-10, blocks: [25735201, 26380783]}
eval_window: {chain: ethereum, from: 2026-11-08, to: 2026-11-09, blocks: [26366424, 26373598]}
"""


def test_a_run_answers_over_the_window_or_the_eval_window(tmp_path):
    write_question(tmp_path, "q", TWO_WINDOWS)
    full = load_question(tmp_path, "q")
    sliced = load_question(tmp_path, "q", "eval_window")
    assert (full.window_key, full.blocks, full.window["from"].isoformat()) == ("window", {"ethereum": (25735201, 26380783)}, "2026-08-12")
    assert (sliced.window_key, sliced.blocks, sliced.window["from"].isoformat()) == ("eval_window", {"ethereum": (26366424, 26373598)}, "2026-11-08")


def test_an_eval_run_needs_an_eval_window(tmp_path):
    write_question(tmp_path, "q", "question: q\nwindow: {chain: ethereum, blocks: [100, 200]}\n")
    with pytest.raises(BadInput, match="has no 'eval_window'; run bj answer without --eval"):
        load_question(tmp_path, "q", "eval_window")


def test_a_bad_eval_window_fails_a_full_run_too(tmp_path):
    write_question(tmp_path, "q", "question: q\nwindow: {chain: ethereum, blocks: [100, 200]}\neval_window: {blocks: [150, 160]}\n")
    with pytest.raises(BadInput, match=re.escape("'eval_window.blocks' as [from, to] needs 'eval_window.chain'")):
        load_question(tmp_path, "q")


INPUTS = """question: Which fills?
inputs:
  - name: fills
    source: polygon.polymarket_ctf_exchange_v2
    filter:
      wallets: ["0x28C6c06298d514Db089934071355E5743bf21d60"]
      coins: ["PURR/USDC", "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"]
  - name: metadata
    source: polymarket.markets
"""


def write_fills(tmp_path, text):
    folder = tmp_path / "answers" / "fills"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "question.yaml").write_text(text)
    return load_question(tmp_path, "fills")


def test_input_filters_lowercase_hex_and_keep_other_values(tmp_path):
    assert input_filters(write_fills(tmp_path, INPUTS)) == {"fills": {
        "wallets": ["0x28c6c06298d514db089934071355e5743bf21d60"],
        "coins": ["PURR/USDC", "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"],
    }}


@pytest.mark.parametrize(("written", "value"), [('"it\'s"', "it's"), ("'a\\b'", "a\\b")])
def test_loading_refuses_a_filter_value_sql_would_misread(tmp_path, written, value):
    with pytest.raises(BadInput, match=re.escape(f"answers/fills/question.yaml: 'inputs[0].filter.coins' holds {value!r}")):
        write_fills(tmp_path, INPUTS.replace('"PURR/USDC"', written))


@pytest.mark.parametrize(("written", "value"), [
    ('"0x28C6c06298d514Db089934071355E5743bf21d60 "', "0x28C6c06298d514Db089934071355E5743bf21d60 "),
    ('" 0xabc"', " 0xabc"),
    ('"0xab cd"', "0xab cd"),
    ('"0xabc\\n"', "0xabc\n"),
])
def test_loading_refuses_whitespace_in_a_hex_value(tmp_path, written, value):
    with pytest.raises(BadInput, match=re.escape(f"answers/fills/question.yaml: 'inputs[0].filter.wallets' holds {value!r}")):
        write_fills(tmp_path, INPUTS.replace('"0x28C6c06298d514Db089934071355E5743bf21d60"', written))


def test_a_named_filter_on_an_input_with_no_source_is_checked_too(tmp_path):
    text = "question: q\ninputs:\n  - name: holders\n    mart: latest_balances\n    filter: {wallets: [\"0xabc \"]}\n"
    with pytest.raises(BadInput, match=re.escape("'inputs[0].filter.wallets' holds '0xabc '")):
        write_fills(tmp_path, text)


@pytest.mark.parametrize("filter_text", ['{wallets: "0xAbC"}', "{wallets: [0xAbC]}", '["0xabc"]'])
def test_a_filter_must_be_lists_of_strings_on_an_input_with_no_source(tmp_path, filter_text):
    text = f"question: q\ninputs:\n  - name: holders\n    mart: latest_balances\n    filter: {filter_text}\n"
    with pytest.raises(BadInput, match=re.escape("inputs[0].filter")):
        write_fills(tmp_path, text)


@pytest.mark.parametrize("name", ["7", "[a]", '""'])
def test_an_input_name_must_be_a_non_empty_string(tmp_path, name):
    with pytest.raises(BadInput, match=re.escape("inputs[0].name")):
        write_fills(tmp_path, f"question: q\ninputs:\n  - name: {name}\n    mart: latest_balances\n")


def test_loading_refuses_two_filtered_inputs_with_one_name(tmp_path):
    text = INPUTS.replace("name: metadata", "name: fills\n    filter: {wallets: []}")
    with pytest.raises(BadInput, match=re.escape(
            "answers/fills/question.yaml: 'inputs[1].name' is 'fills', which 'inputs[0]' also has; two inputs with a filter need two names")):
        write_fills(tmp_path, text)


def test_two_inputs_may_share_a_name_when_one_has_no_filter(tmp_path):
    question = write_fills(tmp_path, INPUTS.replace("name: metadata", "name: fills"))
    assert list(input_filters(question)) == ["fills"]


def test_allow_narrowed_must_be_boolean(tmp_path):
    folder = tmp_path / "answers" / "fills"
    folder.mkdir(parents=True)
    (folder / "question.yaml").write_text(
        "question: Which fills?\ninputs: [{source: polygon.polymarket_ctf, allow_narrowed: sometimes}]\n")
    with pytest.raises(BadInput, match=r"inputs\[0\].allow_narrowed' must be boolean"):
        load_question(tmp_path, "fills")


REFERENCED = """question: How much flowed?
analyses: [headline, by_day]
window: {chain: ethereum, blocks: [100, 200]}
eval_window: {chain: ethereum, blocks: [100, 110]}
reference:
  analysis: by_day
  key: [day, token]
  value: amount
  tolerance: {kind: relative, value: 0.001}
"""


def referenced(tmp_path, text=REFERENCED, rows="day,token,amount\n"):
    folder = tmp_path / "answers" / "flows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "question.yaml").write_text(text)
    if rows is not None:
        (folder / "reference.csv").write_text(rows)
    return load_question(tmp_path, "flows")


def test_a_reference_names_its_analysis_key_value_and_tolerance(tmp_path):
    assert referenced(tmp_path).reference == Reference("by_day", ("day", "token"), "amount", "relative", Decimal("0.001"))


@pytest.mark.parametrize("old, new, message", [
    ("analysis: by_day", "analysis: by_week", "'reference.analysis' must be one of the analyses"),
    ("key: [day, token]", "key: []", "'reference.key'"),
    ("value: amount", "value: day", "'reference.value'"),
    ("kind: relative", "kind: loose", "'reference.tolerance.kind' must be absolute or relative"),
    ("value: 0.001", "value: -1", "'reference.tolerance.value'"),
    ("eval_window: {chain: ethereum, blocks: [100, 110]}\n", "", "'reference' needs 'eval_window'"),
    ("  value: amount", "  value: amount\n  colour: red", "'reference' has unknown key 'colour'"),
])
def test_a_malformed_reference_is_bad_input(tmp_path, old, new, message):
    with pytest.raises(BadInput, match=message):
        referenced(tmp_path, REFERENCED.replace(old, new))


def test_a_reference_without_its_csv_is_bad_input(tmp_path):
    with pytest.raises(BadInput, match="answers/flows/reference.csv does not exist"):
        referenced(tmp_path, rows=None)
