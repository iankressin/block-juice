"""bj answer: run a question's dbt analyses on the warehouse and check the data behind them."""

import csv
import json
import os
import shutil
import subprocess
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from dbt.cli.main import dbtRunner, dbtRunnerResult
from dbt.version import __version__ as dbt_version

from pipeline.analysis.reference import reference_check
from pipeline.analysis.specification import ChainBlocks, block_ranges
from pipeline.analysis.store import RunStore, answer_lock
from pipeline.analysis.domain import Input, LastRun, Result, Check, jsonable, cell_text, headline
from pipeline.cli import BadInput, coverage, require_env, utc_iso
from pipeline.cli.coverage import Coverage
from pipeline.cli.question import Question, SourceInput, WindowKey, load_question
from pipeline.warehouse import connect

# dbt's own logs and usage stats are off: the summary reports what matters, and the stats call the network.
DBT_FLAGS = ("--log-level", "none", "--no-send-anonymous-usage-stats")


def upstream_inputs(manifest: dict, unique_ids: Iterable[str]) -> list[Input]:
    """The dbt sources the given nodes depend on, directly or through other nodes."""
    found, seen, stack = set(), set(), list(unique_ids)
    while stack:
        unique_id = stack.pop()
        if unique_id in seen:
            continue
        seen.add(unique_id)
        if unique_id in manifest["sources"]:
            source = manifest["sources"][unique_id]
            found.add(Input(source["source_name"], source["name"], f"{source['schema']}.{source['identifier']}"))
        else:
            stack.extend(manifest["nodes"].get(unique_id, {}).get("depends_on", {}).get("nodes", []))
    return sorted(found)


def dbt_tests_check(statuses: Iterable[tuple[str, str]]) -> Check:
    """From each test's (name, status): passed when no test failed or errored. Names the tests that warned or failed."""
    statuses = list(statuses)
    failed = sorted(name for name, status in statuses if status in ("fail", "error"))
    warned = sorted(name for name, status in statuses if status == "warn")
    counts = Counter(status for _, status in statuses)
    parts = [f"{counts['pass']} passed"]
    if warned:
        parts.append(f"{len(warned)} warned: {', '.join(warned)}")
    if counts["skipped"]:
        parts.append(f"{counts['skipped']} skipped")
    if failed:
        parts.append(f"{len(failed)} failed: {', '.join(failed)}")
    return Check("dbt_tests", not failed, ", ".join(parts))


def dead_letters_check(counts: dict[Input, tuple[int, int]]) -> Check:
    detail = "; ".join(f"{i.name} {pending} pending, {parked} parked" for i, (pending, parked) in counts.items())
    return Check("dead_letters", all(sum(c) == 0 for c in counts.values()), detail or "no inputs")


def freshness_check(last_runs: dict[Input, LastRun | None]) -> Check:
    detail = "; ".join(
        f"{i.name} finished {utc_iso(run.finished_at)}" if run else f"{i.name} has no successful run"
        for i, run in last_runs.items()
    )
    return Check("freshness", all(last_runs.values()), detail or "no inputs")


def stream_inputs(
    question: Question, inputs: Iterable[Input], sources: Collection[str], streams: Collection[str]
) -> list[SourceInput]:
    """The question's inputs that read a stream source. Every stream source the analyses read needs one,
    so its filter is on record, and the question then needs window.blocks. An input's source must be in SOURCES.
    A source on a chain that window.blocks leaves out needs none: a mart that stacks chains reads it, but the
    analyses keep to the window's chains."""
    label = f"answers/{question.slug}/question.yaml"
    for i in question.sources:
        if i.source not in sources:
            raise BadInput(
                f"{label}: an input names {i.source}, which is not in SOURCES; stream sources: {', '.join(streams) or 'none'}"
            )
    declared = [i for i in question.sources if i.source in streams]
    named = {i.source for i in declared}
    for read in inputs:
        outside_window = bool(question.blocks) and read.name.split(".")[0] not in question.blocks
        if read.name in streams and read.name not in named and not outside_window:
            raise BadInput(
                f"{label}: the analyses read the stream source {read.name}; "
                f"add an input with source: {read.name} and the filter it needs"
            )
    if declared and not question.blocks and question.window.get("scope") != "loaded":
        raise BadInput(
            f"{label}: inputs read the stream source {', '.join(sorted(named))}, so set {question.window_key}.blocks: [from, to]"
        )
    return declared


def coverage_check(
    inputs: Iterable[SourceInput],
    coverages: dict[str, Coverage],
    blocks: dict[str, ChainBlocks],
    window_key: WindowKey = "window",
) -> Check:
    """Passed when each stream input's source has loaded every block of the window on its chain, for the
    addresses its filter names."""
    details, passed = [], True
    for i in inputs:
        loaded = coverages[i.source]
        span = f"loaded {loaded.start_block}-{loaded.cursor}" if loaded.cursor is not None else "nothing loaded"
        blocks_for_chain = blocks.get(i.chain)
        if not blocks_for_chain:
            passed = False
            details.append(f"{i.source} ({span}): {window_key}.blocks has no blocks for {i.chain}")
            continue
        if loaded.evidence is not None:
            # The standing cursor can be empty even when a scope loaded the entire requested range.
            span = "recorded loads"
        for window in block_ranges(blocks_for_chain):
            gaps = loaded.gaps(window, i.filter, all_wallets=i.all_wallets)
            passed = passed and not gaps
            details.append(
                f"{i.source} ({span}): {', '.join(gaps)}"
                if gaps
                else f"{i.source} ({span}) covers blocks {window[0]}-{window[1]} and the filter"
            )
    return Check("coverage", passed, "; ".join(details))


def coverage_var(inputs: Iterable[SourceInput], coverages: dict[str, Coverage]) -> dict[str, dict[str, Any]]:
    """var('coverage') for the dbt tests: per stream source, what its recorded loads prove for the
    inputs' own filter, as coverage_check reads them. Inputs that share a source take the narrowest
    filter that holds each one's: the keys they all name, with every value any of them names."""
    grouped: dict[str, list[SourceInput]] = {}
    for i in inputs:
        grouped.setdefault(i.source, []).append(i)
    var = {}
    for source, group in grouped.items():
        keys = set.intersection(*(set(i.filter) for i in group))
        wanted = {key: sorted({value for i in group for value in i.filter[key]}) for key in sorted(keys)}
        var[source] = coverages[source].proven(wanted, all_wallets=any(i.all_wallets for i in group))
    return var


def loaded_check(inputs: Iterable[SourceInput], coverages: dict[str, Coverage]) -> Check:
    """Lists each stream input's recorded loads. Fails when a filter narrowed a load, when none is
    recorded, or when blocks were loaded before coverage was recorded, unless the input sets allow_narrowed."""
    details, passed = [], True
    for i in inputs:
        records = coverages[i.source].evidence or ()
        if not records:
            ending = (", which the input allows" if i.allow_narrowed
                      else "; backfill the source with a new SOURCE_BACKFILL_ID, or set allow_narrowed: true on the input")
            passed = passed and i.allow_narrowed
            details.append(f"{i.source}: loaded rows only; no recorded load, so its filter is unknown{ending}")
            continue
        narrowed = sorted({k for r in records for k in r["config"]["filter"] if k in r["config"]["unrestricted"]})
        loads = "; ".join(
            f"{', '.join(f'{k} ({len(v)})' for k, v in sorted(r['config']['filter'].items())) or 'no filter'}"
            f" from block {r['config']['startBlock']}, blocks {r['first']}-{r['last']}"
            f"{'' if r['verified'] else ' (unverified)'}"
            for r in records
        )
        ending = ""
        if narrowed:
            keys = ", ".join(narrowed)
            ending = (f"; narrowed by {keys}, which the input allows" if i.allow_narrowed
                      else f"; narrowed by {keys}; set allow_narrowed: true on the input when the question is about whatever is loaded")
            passed = passed and i.allow_narrowed
        # A first record that starts above its startBlock continues a legacy cursor: the rows below it
        # were loaded under a filter nobody recorded.
        start = min(r["config"]["startBlock"] for r in records)
        first = min(r["first"] for r in records)
        if first > start:
            gap = f"; blocks {start}-{first - 1} were loaded before coverage was recorded"
            ending += (f"{gap}, which the input allows" if i.allow_narrowed
                       else f"{gap}, so their filter is unknown; backfill the source with a new SOURCE_BACKFILL_ID, "
                            "or set allow_narrowed: true on the input")
            passed = passed and i.allow_narrowed
        noun = "load" if len(records) == 1 else "loads"
        details.append(f"{i.source}: loaded rows only; {len(records)} recorded {noun}: {loads}{ending}")
    return Check("coverage", passed, "; ".join(details))


def answer_document(
    question: Question,
    answered_at: datetime,
    results: Sequence[Result],
    dead_letters: dict[Input, tuple[int, int]],
    last_runs: dict[Input, LastRun | None],
    checks: Sequence[Check],
    provenance: dict[str, Any],
) -> dict[str, Any]:
    """answer.json, in the key order readers expect."""
    return {
        "question": question.question,
        "slug": question.slug,
        "answered_at": utc_iso(answered_at.replace(microsecond=0)),
        "value": jsonable(headline(results)),
        "definitions": question.definitions,
        "alternatives": list(question.alternatives),
        "window": jsonable(question.window),
        "eval": question.window_key == "eval_window",
        "results": [
            {
                "analysis": result.analysis,
                "path": f"results/{result.analysis}.csv",
                "columns": result.columns,
                "rows": result.row_count if result.row_count is not None else len(result.rows),
                "sql": result.sql,
            }
            for result in results
        ],
        "inputs": [
            {
                "source": i.name,
                "raw_table": i.raw_table,
                "last_run": jsonable(asdict(last_runs[i])) if last_runs[i] else None,
                "dead_letters": {"pending": pending, "parked": parked},
            }
            for i, (pending, parked) in dead_letters.items()
        ],
        "checks": [{"name": c.name, "status": "passed" if c.passed else "failed", "detail": c.detail} for c in checks],
        "provenance": provenance,
    }


def dbt(project: Path, *args: str) -> dbtRunnerResult:
    return dbtRunner().invoke([*args, "--project-dir", str(project), "--profiles-dir", str(project), *DBT_FLAGS])


@contextmanager
def question_paths(project: Path, folder: Path) -> Iterator[None]:
    """Point dbt at one answer's analyses and macros, as paths from the dbt project, and restore the environment after."""
    names = {
        "BJ_ANALYSES": Path(os.path.relpath(folder / "analyses", project)).as_posix(),
        "BJ_MACROS": Path(os.path.relpath(folder / "macros", project)).as_posix(),
    }
    before = {name: os.environ.get(name) for name in names}
    os.environ.update(names)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def dbt_error(result: dbtRunnerResult) -> str:
    if result.exception is not None:
        message = str(result.exception)
    else:
        message = "; ".join(
            f"{r.node.name}: {r.message}" for r in result.result.results if str(r.status) in ("error", "fail")
        )
    return " ".join(message.split()) or "unknown error"


def compile_analyses(project: Path, names: Sequence[str], blocks: dict[str, ChainBlocks], parameters=None):
    from pipeline.analysis.compiler import QueryCompiler
    return QueryCompiler(dbt, dbt_error).compile(project, names, blocks, parameters)


@dataclass(frozen=True)
class Event:
    """A record in this checkout's Dagster history: the run it came from, and when (Unix seconds)."""

    run_id: str
    at: float


def upstream_tests(manifest: dict, analysis_ids: Sequence[str]) -> dict[str, list[str]]:
    """Each data test on a model or source above the marts the analyses read, with the marts it sits
    above. The marts' own tests are left out, as are tests tagged `coverage`, which
    run_dbt_tests selects by tag, and unit tests, which check code the marts' build ran."""
    nodes = manifest["nodes"]
    marts = {p for a in analysis_ids for p in nodes[a]["depends_on"]["nodes"] if p.startswith("model.")}
    above: dict[str, set[str]] = {}
    for mart in marts:
        stack = list(nodes[mart]["depends_on"]["nodes"])
        while stack:
            unique_id = stack.pop()
            if mart in above.setdefault(unique_id, set()):
                continue
            above[unique_id].add(mart)
            stack.extend(nodes.get(unique_id, {}).get("depends_on", {}).get("nodes", []))
    tests = {}
    for unique_id, node in nodes.items():
        parents = set(node["depends_on"]["nodes"]) if node.get("resource_type") == "test" else set()
        if not parents or parents & marts or "coverage" in node.get("tags", []):
            continue
        fed = set().union(*(above.get(parent, set()) for parent in parents))
        if fed:
            tests[unique_id] = sorted(fed)
    return tests


def stale_tests(tests: dict[str, list[str]], builds: dict[str, Event | None], passes: dict[str, Event | None]) -> list[str]:
    """The tests that have not passed since each mart above them was last built. A pass counts when it came
    in the run that built the mart, which tests a model before what it feeds, or in a later run. Without a
    record of the build or of a pass, the test is stale."""

    def covered(test: str, mart: str) -> bool:
        built, passed = builds.get(mart), passes.get(test)
        return built is not None and passed is not None and (passed.run_id == built.run_id or passed.at >= built.at)

    return sorted(test for test, marts in tests.items() if not all(covered(test, mart) for mart in marts))


def asset_key(manifest: dict, unique_id: str):
    """The Dagster asset key the pipeline's dbt assets give a model."""
    from dagster_dbt import DagsterDbtTranslator

    return DagsterDbtTranslator().get_asset_spec(manifest, unique_id, None).key


def check_key(manifest: dict, unique_id: str):
    """The Dagster asset check key the pipeline's dbt assets give a test; None when it maps to none."""
    from dagster_dbt import DagsterDbtTranslator
    from dagster_dbt.asset_utils import get_asset_check_key_for_test

    return get_asset_check_key_for_test(manifest, DagsterDbtTranslator(), unique_id, None)


def dagster_history(manifest: dict, tests: dict[str, list[str]]) -> tuple[dict[str, Event | None], dict[str, Event | None]]:
    """From this checkout's Dagster history: when each mart in `tests` was last materialized, and when each
    test last passed. A test whose latest run failed or warned has no pass."""
    import dagster as dg

    instance = dg.DagsterInstance.get()
    builds: dict[str, Event | None] = {}
    for mart in sorted({mart for marts in tests.values() for mart in marts}):
        entry = instance.get_latest_materialization_event(asset_key(manifest, mart))
        builds[mart] = Event(entry.run_id, entry.timestamp) if entry else None
    keys = {test: check_key(manifest, test) for test in tests}
    latest = instance.event_log_storage.get_latest_asset_check_execution_by_key([k for k in keys.values() if k])
    passes: dict[str, Event | None] = {}
    for test, key in keys.items():
        record = latest.get(key) if key else None
        passed = record is not None and record.status.value == "SUCCEEDED" and record.event is not None
        passes[test] = Event(record.run_id, record.event.timestamp) if passed else None
    return builds, passes


def run_dbt_tests(
    project: Path, names: Sequence[str], coverage: dict[str, dict[str, Any]], upstream: Sequence[str] = (), parameters=None
) -> Check:
    """The dbt tests on the marts the analyses read, the tests tagged `coverage` upstream of them, and
    `upstream`: the other tests above the marts that have not passed since the marts were built (stale_tests).
    The rest passed in the runs that built the marts, and a pipeline's dbt build skips what sits downstream
    of a failure. Tests tagged `coverage`, such as tests/erc20_transfers_match_balances.sql, reconcile
    history with state over what each stream source loaded, which only bj answer passes, in
    var('coverage') (coverage_var); in a build they compare nothing, so bj answer always runs them."""
    values = dict(parameters or {})
    if coverage:
        values["coverage"] = coverage
    variables = ("--vars", json.dumps(values)) if values else ()
    selection = [selector for name in names for selector in (f"1+{name}", f"+{name},tag:coverage")]
    selection += list(upstream)
    with TemporaryDirectory(prefix="bj-dbt-check-") as target:
        result = dbt(project, "test", "--select", *selection, *variables,
                     "--target-path", target, "--log-path", str(Path(target) / "logs"))
    if result.exception is not None:
        raise BadInput(f"dbt test could not run: {dbt_error(result)}")
    return dbt_tests_check((r.node.name, str(r.status)) for r in result.result.results)


def last_successful_run(cursor, source: Input) -> LastRun | None:
    from pipeline.analysis.executor import latest_ingestion_runs
    runs, _ = latest_ingestion_runs(cursor, [source])
    return runs[source]


def read_warehouse(manifest, analysis_ids, inputs, *, policy=None, expected_columns=None, grain=None):
    from pipeline.analysis.executor import read_warehouse as execute
    return execute(connect, manifest, analysis_ids, inputs, policy=policy, expected_columns=expected_columns, grain=grain)


def git(repo_root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def provenance(repo_root: Path) -> dict[str, Any]:
    # Generated answers do not make the code dirty, but the authored question specifications do.
    status = git(repo_root, "status", "--porcelain", "--", ".", ":(exclude)answers")
    questions = git(repo_root, "status", "--porcelain", "--", ":(glob)answers/*/question.yaml",
                    ":(glob)answers/*/analyses/**", ":(glob)answers/*/macros/**", ":(glob)answers/*/reference.csv")
    return {
        "git_sha": git(repo_root, "rev-parse", "HEAD"),
        "git_dirty": bool(status or questions) if status is not None and questions is not None else None,
        "dbt_version": dbt_version,
    }


def write_answer(folder: Path, results: Sequence[Result], document: dict[str, Any], *, artifacts=None) -> None:
    # Prepare every file before touching an existing answer. The previous narrative and reports
    # belong to those previous results; retaining them beside new rows would misrepresent the answer.
    with TemporaryDirectory(prefix=".answer-", dir=folder.parent) as temporary:
        prepared = Path(temporary)
        results_dir = prepared / "results"
        results_dir.mkdir()
        for result in results:
            if result.csv_path is not None:
                shutil.copyfile(result.csv_path, results_dir / f"{result.analysis}.csv")
                continue
            with open(results_dir / f"{result.analysis}.csv", "w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file, lineterminator="\n")
                writer.writerow(result.columns)
                writer.writerows([cell_text(value) for value in row] for row in result.rows)
        (prepared / "answer.json").write_text(
            json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        for name, content in (artifacts or {}).items():
            if name not in {"question.yaml", "spec.json", "manifest.json"}:
                raise BadInput(f"unsupported execution artifact {name}")
            (prepared / name).write_text(content if isinstance(content, str) else json.dumps(jsonable(content), indent=2) + "\n", encoding="utf-8")
        # This is the remote document's identity, not report content. Retain it so a later gdoc
        # publication updates that document rather than creating a second one.
        with answer_lock(folder):
            for state in (folder / "reports").glob("*.gdoc.json"):
                (prepared / "reports").mkdir(exist_ok=True)
                shutil.copy2(state, prepared / "reports" / state.name)
            RunStore(folder).publish(prepared)


def run(repo_root: Path, slug: str, window_key: WindowKey = "window") -> int:
    import sys
    from pipeline.analysis.runner import run as run_analysis
    return run_analysis(sys.modules[__name__], repo_root, slug, window_key)
