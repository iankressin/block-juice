"""An answer's analyses compile from its own folder, and read their subject from question.yaml."""
import json
import tempfile
from pathlib import Path

from dbt.cli.main import dbtRunner

from pipeline.analysis.specification import input_filters
from pipeline.cli import answer
from pipeline.cli.question import load_question

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "transformation"
PROFILE = {"WAREHOUSE_HOST": "localhost", "WAREHOUSE_PORT": "1", "WAREHOUSE_USER": "x",
           "WAREHOUSE_PASSWORD": "x", "WAREHOUSE_DB": "warehouse", "DBT_SCHEMA": "analytics"}
SLUG = "rn1-polymarket-fills-2026-11-08"
WALLET = "0x2005d16a84ceefa912d4e380cd32e7ff827875ea"


def compiled(tmp_path, monkeypatch, variables):
    for name, value in PROFILE.items():
        monkeypatch.setenv(name, value)
    with answer.question_paths(PROJECT, ROOT / "answers" / SLUG):
        result = dbtRunner().invoke([
            "compile", "--select", "by_role", "--vars", json.dumps(variables),
            "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT), "--target-path", str(tmp_path),
            "--log-path", str(tmp_path), "--no-populate-cache", *answer.DBT_FLAGS])
    assert result.success, result.exception
    return result.result.results[0].node.compiled_code


def test_an_analysis_reads_its_subject_from_question_yaml(tmp_path, monkeypatch):
    question = load_question(ROOT, SLUG)
    sql = compiled(tmp_path, monkeypatch, {"window": {"polygon": [1, 2]}, "inputs": input_filters(question)})
    assert f"f.wallet in ('{WALLET}')" in sql


def test_without_bj_answer_the_analysis_compiles_to_sql_that_fails(tmp_path, monkeypatch):
    sql = compiled(tmp_path, monkeypatch, {"window": {"polygon": [1, 2]}})
    assert "'no values for wallet_fills.wallets: run bj answer'::bigint)" in sql


def test_a_misspelled_input_name_names_the_inputs_question_yaml_has(tmp_path, monkeypatch):
    sql = compiled(tmp_path, monkeypatch, {"window": {"polygon": [1, 2]}, "inputs": {"fills": {"wallets": [WALLET]}}})
    assert "('question.yaml has no input wallet_fills with a filter; inputs with one: fills'::bigint)" in sql


def test_a_misspelled_filter_key_names_the_keys_the_input_has(tmp_path, monkeypatch):
    sql = compiled(tmp_path, monkeypatch, {"window": {"polygon": [1, 2]}, "inputs": {"wallet_fills": {"wallet": [WALLET]}}})
    assert "('input wallet_fills in question.yaml has no values for wallets; its filter keys: wallet'::bigint)" in sql


def test_an_analysis_calls_a_macro_from_its_answers_own_macros_folder(tmp_path, monkeypatch):
    # dbt writes a compiled analysis at its path from the project, so a folder outside the repo would climb
    # out of the target path; dbt's own ignored target/ folder keeps it inside.
    (PROJECT / "target").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=PROJECT / "target") as scratch:
        sql = compile_own_macro(Path(scratch), tmp_path, monkeypatch)
    assert sql.strip() == "select 'from the answer folder' as said"


def compile_own_macro(folder, tmp_path, monkeypatch):
    (folder / "analyses").mkdir()
    (folder / "macros").mkdir()
    (folder / "macros" / "own.sql").write_text("{% macro own_answer_macro() %}'from the answer folder'{% endmacro %}\n")
    (folder / "analyses" / "headline.sql").write_text("select {{ own_answer_macro() }} as said\n")
    for name, value in PROFILE.items():
        monkeypatch.setenv(name, value)
    with answer.question_paths(PROJECT, folder):
        result = dbtRunner().invoke([
            "compile", "--select", "headline", "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT),
            "--target-path", str(tmp_path / "target"), "--log-path", str(tmp_path), "--no-populate-cache",
            *answer.DBT_FLAGS])
    assert result.success, result.exception
    return result.result.results[0].node.compiled_code
