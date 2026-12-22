"""Run the question's SQL on small, paired trades in a separate Postgres database."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg2
import pytest
from jinja2 import Environment
from test_warehouse import scratch

from pipeline.analysis.specification import block_ranges, input_filters, load_question
from pipeline.source_config import source_env_values

ROOT = Path(__file__).resolve().parents[2]
ANSWER = ROOT / "answers/weekend-brent"
START = datetime(2026, 12, 18, 23, tzinfo=timezone.utc)
MARKET = input_filters(load_question(ROOT, ANSWER.name))["tape"]["coins"][0]


def test_each_calendar_weekend_has_its_own_bounded_scope_and_the_evaluation_is_inside_the_event():
    full = load_question(ROOT, ANSWER.name)
    evaluation = load_question(ROOT, ANSWER.name, "eval_window")
    weekends = full.parameters["weekends"]
    intervals = block_ranges(full.blocks["hypercore"])
    assert len(intervals) == len(weekends) == 7
    expected = [START.date() - timedelta(weeks=i) for i in reversed(range(7))]
    assert [date.fromisoformat(item["friday"]) for item in weekends] == expected
    assert [item["kind"] for item in weekends] == ["roll", "control", "control", "holiday", "control", "roll", "event"]
    for item, span in zip(weekends, intervals):
        name = ANSWER.name if item["kind"] == "event" else f"{ANSWER.name}-{item['friday']}"
        folder = ROOT / "ingestion/sources/hypercore-fills/scopes" / name
        bounds = source_env_values(folder / ".env.example")
        assert span == (int(bounds["START_BLOCK"]), int(bounds["END_BLOCK"]))
    first, last = evaluation.blocks["hypercore"]
    assert intervals[-1][0] <= first <= last <= intervals[-1][1]
    assert evaluation.parameters["last_minute_only"] and not full.parameters["last_minute_only"]


@pytest.fixture
def db(scratch):
    with closing(psycopg2.connect(**scratch)) as conn, conn, conn.cursor() as cur:
        cur.execute("""
            set time zone 'America/Sao_Paulo';
            create temporary table hypercore_fills (
                block_number bigint, block_timestamp timestamptz, fill_index int, fill_time timestamptz,
                coin text, tid bigint, oid bigint, user_address text, side text, is_taker boolean,
                sz numeric, px numeric, notional numeric
            )
        """)
        yield cur


def trade(db, block, minute, size, user="a", *, price=80, side="B", order=None, index=0, coin=None):
    when = START + timedelta(minutes=minute)
    for taker in (True, False):
        db.execute("insert into hypercore_fills values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                   (block, when, index + int(not taker), when, coin or MARKET, index, order or block,
                    user if taker else "maker", side if taker else ("B" if side == "A" else "A"),
                    taker, size, price, size * price))


def query(db, name, *, evaluation=False, report_times=None):
    question = load_question(ROOT, ANSWER.name, "eval_window" if evaluation else "window")
    settings = {**question.parameters, "inputs": input_filters(question),
                "window": {"hypercore": [160, 169] if evaluation else [[100, 129], [150, 199]]}}
    if report_times is not None:
        settings["report_times"] = report_times
    paths = [ROOT / "transformation/macros/window.sql", ROOT / "transformation/macros/inputs.sql",
             *sorted((ANSWER / "macros").glob("*.sql")), ANSWER / f"analyses/{name}.sql"]
    template = Environment().from_string("\n".join(path.read_text() for path in paths))
    db.execute(template.render(ref=lambda table: f'pg_temp."{table}"', var=settings.get))
    columns = [c.name for c in db.description]
    assert columns == question.expected_columns[name]
    rows = [dict(zip(columns, row)) for row in db.fetchall()]
    if name in question.grain:
        keys = [tuple(row[key] for key in question.grain[name]) for row in rows]
        assert len(set(keys)) == len(rows)
    return rows


def test_minute_grid_counts_each_trade_once_and_orders_by_block_and_fill_index(db):
    trade(db, 99, 0, 800)
    trade(db, 100, -1, 200)
    trade(db, 101, 0, 2, "a", price=81, side="A", index=2, order=5)
    trade(db, 101, 0, 1, "a", price=80, side="A", index=0, order=5)
    trade(db, 102, 0, 3, "b", price=79)
    trade(db, 130, 0, 200)
    trade(db, 150, 1, 200, coin="other")
    trade(db, 199, 2879, 4)
    trade(db, 199, 2880, 300, index=2)
    minutes = [r for r in query(db, "minute") if r["kind"] == "event"]
    assert len(minutes) == 2880
    assert sum(r["size"] for r in minutes) == 10
    first, empty = minutes[:2]
    assert [first[k] for k in ("open", "high", "low", "close", "quote_value")] == [80, 81, 79, 79, 479]
    assert [first[k] for k in ("size", "executions", "buy_size", "sell_size", "takers")] == [6, 3, 3, 3, 2]
    assert first["vwap"] == Decimal("79.83333333")
    assert empty["size"] == empty["executions"] == 0
    assert empty["open"] is empty["close"] is empty["vwap"] is None
    peaks = query(db, "peaks")
    leader = next(r for r in peaks if r["minute_rank"] == 1 and r["peak_rank"] == 1)
    assert (leader["orders"], leader["executions"], leader["size"], leader["blocks"]) == (1, 2, 3, 1)
    checks = [r for r in query(db, "reconciliation") if r["fill_rows"]]
    assert sum(r["fill_rows"] for r in checks) == 8
    assert all(r["invalid_pairs"] == 0 and r["taker_size"] == r["half_size"] for r in checks)


def test_removing_a_leader_reduces_the_whole_denominator_and_can_move_the_peaks(db):
    # Two minutes tie for third. The final trade after reopening is outside the window.
    for i, (user, amount) in enumerate([("a", 10), ("b", 8), ("c", 7), ("d", 7), ("a", 5), ("e", 4), ("f", 3)]):
        trade(db, 101 + i, i, amount, user)
    trade(db, 100, -5, 100, "early")
    trade(db, 150, 2879, 2, "f")
    trade(db, 151, 2881, 100, "late")
    assert query(db, "headline") == [{"peak_size_pct": Decimal("54.35")}]
    accounts = query(db, "accounts")
    assert accounts[0]["size"] == 15
    assert accounts[0]["peak_size"] == 10
    assert accounts[2]["peak_rank"] == 3 and accounts[3]["peak_rank"] is None
    rows = [r for r in query(db, "sensitivity") if r["kind"] == "event"]

    def amounts(basis, n, method, cutoff="main"):
        row, = [r for r in rows if r["bucket_minutes"] == 1 and r["metric"] == "size"
                and r["ranking_basis"] == basis and r["omit_n"] == n and r["method"] == method
                and r["cutoff"] == cutoff]
        return row["peak_amount"], row["total_amount"]

    assert amounts("none", 0, "fixed") == (25, 46)
    assert amounts("peaks", 1, "fixed") == (15, 31)
    assert amounts("weekend", 1, "reranked") == (22, 31)
    assert amounts("weekend", 5, "reranked") == (4, 4)
    assert amounts("none", 0, "fixed", "early_start") == (118, 146)
    assert amounts("none", 0, "fixed", "early_end") == (25, 44)
    changed, = [r for r in rows if r["bucket_minutes"] == 1 and r["metric"] == "size"
                and r["cutoff"] == "main" and r["ranking_basis"] == "weekend"
                and r["omit_n"] == 1 and r["method"] == "reranked"]
    assert [changed[f"bucket_{i}_utc"] for i in (1, 2, 3)] == [
        START.replace(tzinfo=None) + timedelta(minutes=i) for i in (1, 2, 3)
    ]
    assert [changed[f"amount_{i}"] for i in (1, 2, 3)] == [8, 7, 7]
    assert {r["bucket_minutes"] for r in rows} == {1, 5, 15}
    assert {r["metric"] for r in rows} == {"size", "quote_value", "executions"}


def test_evaluation_only_returns_the_last_minute_and_can_have_no_trades(db):
    trade(db, 159, 2879, 18)
    trade(db, 160, 2878, 5)
    trade(db, 169, 2880, 22)
    assert query(db, "headline", evaluation=True) == [{"peak_size_pct": None}]
    trade(db, 162, 2879, 7)
    row, = query(db, "minute", evaluation=True)
    assert row["minute_utc"].replace(tzinfo=timezone.utc) == START + timedelta(minutes=2879)
    assert (row["size"], row["executions"]) == (7, 1)


@pytest.mark.parametrize("defect", [
    "delete from hypercore_fills where not is_taker",
    "update hypercore_fills set is_taker = true",
    "update hypercore_fills set is_taker = null where not is_taker",
    "update hypercore_fills set side = 'A'",
    "update hypercore_fills set sz = 0",
    "update hypercore_fills set px = px + 1 where is_taker",
    "update hypercore_fills set sz = sz + 1 where is_taker",
    "update hypercore_fills set fill_time = fill_time + interval '1 second' where is_taker",
    "update hypercore_fills set fill_time = null",
    "update hypercore_fills set fill_time = fill_time - interval '3 hours' where not is_taker",
    "update hypercore_fills set notional = 123 where is_taker",
    "update hypercore_fills set oid = null where is_taker",
    "update hypercore_fills set fill_index = 0 where tid = 2 and is_taker",
])
def test_invalid_pairs_fail_the_answer_and_remain_visible_in_reconciliation(db, defect):
    trade(db, 110, 1, 2)
    trade(db, 110, 1, 3, index=2)
    db.execute(defect)
    assert any(r["invalid_pairs"] for r in query(db, "reconciliation"))
    with pytest.raises(psycopg2.Error, match="invalid fill pair"):
        query(db, "headline")


def test_five_minute_baseline_and_matched_controls_do_not_carry_prices_over_gaps(db):
    for i in range(7):
        trade(db, 110 + i, i * 5, 1, str(i), price=70 + i)
    for i, weeks_before in enumerate((2, 4, 5)):
        trade(db, 150 + i, 30 - weeks_before * 7 * 1440, [2, 7, 11][i])
    series = [r for r in query(db, "five_minute") if r["kind"] == "event" and r["omit_n"] == 0]
    assert len(series) == 576
    assert series[6]["prior_30m_vwap"] == Decimal("72.5")
    assert (series[6]["prior_bars"], series[6]["control_size"], series[6]["control_takers"]) == (6, 7, 1)
    assert series[7]["vwap"] is None and series[8]["prior_bars"] == 5
    assert series[8]["prior_30m_vwap"] is None


def test_repeated_report_time_counts_each_trade_once(db):
    posted = "2026-12-20 15:32:52"
    trade(db, 105, 40 * 60 + 33, 7)
    rows = query(db, "report_windows", report_times=[posted, posted])
    assert len(rows) == 12
    assert sum(r["size"] for r in rows) == 7
    assert sum(r["executions"] for r in rows) == 1


def test_report_windows_skip_publication_minute_and_compare_the_same_clock(db):
    # The first post appeared at 15:32:52 UTC. Use only complete minutes on each side.
    anchor = 40 * 60 + 32
    trade(db, 100, anchor - 31, 999)
    trade(db, 101, anchor, 999)
    trade(db, 102, anchor + 31, 999)
    for i in range(6):
        trade(db, 103 + i, anchor - 30 + 5 * i, 1, "a", price=80)
        trade(db, 110 + i, anchor + 1 + 5 * i, 2, "b", price=81)
    for i, weeks in enumerate((2, 4, 5)):
        trade(db, 150 + i, anchor + 1 - weeks * 7 * 1440, [3, 1, 4][i])
    trade(db, 157, anchor + 30, 1, "c", price=81)
    reports = query(db, "report_windows")
    first = [r for r in reports if r["report_utc"] == datetime(2026, 12, 20, 15, 32, 52)]
    assert len(first) == 12
    rows = [r for r in first if not r["omit_n"]]
    assert rows[0]["bar_utc"] == datetime(2026, 12, 20, 15, 33)
    assert rows[0]["control_size"] == 3 and rows[0]["control_takers"] == 1
    assert sum(r["size"] for r in rows) == 13 and sum(r["executions"] for r in rows) == 7
    assert rows[-1]["takers"] == 2 and rows[-1]["active_minutes"] == 2
    assert all((r["prior_bars"], r["prior_30m_vwap"], r["move_bps"]) == (6, 80, 125) for r in rows)
    assert all(r["size"] == 0 and r["move_bps"] is None for r in first if r["omit_n"])
    db.execute("delete from hypercore_fills where block_number = 103")
    assert all(r["move_bps"] is None for r in query(db, "report_windows") if r["report_utc"] == rows[0]["report_utc"])
    assert query(db, "report_windows", evaluation=True) == []
