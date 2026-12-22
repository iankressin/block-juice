"""answers/<slug>/question.yaml, parsed in one place for bj answer and bj report."""

import re
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml

from pipeline.cli import BadInput
from pipeline.analysis.reference import Reference, parse_reference
from pipeline.analysis.spec import ExecutionPolicy, validate_contracts
from pipeline.analysis.scope import validate_token_scope

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# A dbt node name, and nothing a dbt selector would read as a method, graph operator or path.
ANALYSIS = re.compile(r"^[A-Za-z0-9_]+$")
SOURCE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
CHAIN = re.compile(r"^[a-z][a-z0-9_]*$")

# The question's own span, or the slice of it that bj answer --eval runs: a factory build's eval window.
WindowKey = Literal["window", "eval_window"]
BlockRange = tuple[int, int]
ChainBlocks = BlockRange | tuple[BlockRange, ...]


def block_ranges(blocks: ChainBlocks) -> tuple[BlockRange, ...]:
    """Iterate over a chain's ranges without changing the variables of single-range analyses."""
    return blocks if isinstance(blocks[0], tuple) else (blocks,)


@dataclass(frozen=True)
class SourceInput:
    """An input that names the source it reads, as <source>.<table>, and the part of the source's
    addresses.json it needs. all_wallets requires a source that reads unrestricted wallet history.
    allow_narrowed lets a `scope: loaded` answer read a load that a filter narrowed."""

    source: str
    filter: dict[str, list[str]]
    all_wallets: bool = False
    allow_narrowed: bool = False

    @property
    def chain(self) -> str:
        """The chain the source reads, which names the source before the dot."""
        return self.source.split(".")[0]


@dataclass(frozen=True)
class Question:
    slug: str
    question: str
    asked: str | None
    definitions: dict[str, str]
    alternatives: tuple[str, ...]
    # The window this answer runs over: question.yaml's window, or its eval_window when window_key says so.
    window: dict[str, Any]
    inputs: tuple[dict[str, Any], ...]
    marts: tuple[str, ...]
    analyses: tuple[str, ...]
    # The blocks of that window, by chain.
    blocks: dict[str, ChainBlocks] = field(default_factory=dict)
    sources: tuple[SourceInput, ...] = ()
    window_key: WindowKey = "window"
    parameters: dict[str, Any] = field(default_factory=dict)
    expected_columns: dict[str, list[str]] = field(default_factory=dict)
    execution: ExecutionPolicy = field(default_factory=ExecutionPolicy)
    freshness: dict[str, Any] = field(default_factory=dict)
    grain: dict[str, list[str]] = field(default_factory=dict)
    parameter_scope: str | None = None
    reference: Reference | None = None
    authored_sha256: str | None = field(default=None, compare=False)
    authored_text: str | None = field(default=None, compare=False, repr=False)


def _strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _string_map(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _block_range(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(block, int) and not isinstance(block, bool) and block >= 0 for block in value)
        and value[0] <= value[1]
    )


def _chain_blocks(value: Any, label: str) -> ChainBlocks:
    """Keep separate ranges separate. A gap between two weekends needs no weekday data."""
    if _block_range(value):
        return tuple(value)
    if isinstance(value, list) and value and all(_block_range(pair) for pair in value):
        if all(left[1] < right[0] for left, right in zip(value, value[1:])):
            return tuple(tuple(pair) for pair in value)
    raise BadInput(f"{label} must be [from, to] with 0 <= from <= to, ordered non-overlapping ranges,"
                   " or a map from chain to those blocks")


def _window_blocks(window: dict[str, Any], label: str, key: WindowKey) -> dict[str, ChainBlocks]:
    """One range or a list of ranges on <key>.chain, or a map by chain."""
    if "blocks" not in window:
        return {}
    blocks = window["blocks"]
    if isinstance(blocks, dict) and blocks and all(isinstance(c, str) and CHAIN.fullmatch(c) for c in blocks):
        return {chain: _chain_blocks(span, f"{label} ({chain}): '{key}.blocks'") for chain, span in blocks.items()}
    spans = _chain_blocks(blocks, f"{label}: '{key}.blocks'")
    if "chain" not in window:
        raise BadInput(f"{label}: '{key}.blocks' as [from, to] needs '{key}.chain'; for several chains, map each to its [from, to]")
    if not isinstance(window["chain"], str) or not CHAIN.match(window["chain"]):
        raise BadInput(f"{label}: '{key}.chain' must be a chain name, such as ethereum")
    return {window["chain"]: spans}


def _filter(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(key, str) and _strings(v) for key, v in value.items())


def _analyses(value: Any) -> bool:
    return _strings(value) and len(value) > 0 and all(ANALYSIS.match(name) for name in value)


# Every key question.yaml may have, the check its value must pass, and the type the error names.
FIELDS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "question": (lambda v: isinstance(v, str) and v.strip() != "", "a non-empty string"),
    "asked": (lambda v: isinstance(v, (date, str)), "a date or a string"),
    "definitions": (_string_map, "a map of strings to strings"),
    "alternatives": (_strings, "a list of strings"),
    "window": (lambda v: isinstance(v, dict), "a map"),
    "eval_window": (lambda v: isinstance(v, dict), "a map"),
    "inputs": (lambda v: isinstance(v, list) and all(isinstance(item, dict) for item in v), "a list of maps"),
    "marts": (_strings, "a list of strings"),
    "analyses": (_analyses, f"a non-empty list of dbt analysis names matching {ANALYSIS.pattern}"),
    "parameter_scope": (lambda v: v == "token_windows", "token_windows"),
    "reference": (lambda v: isinstance(v, dict), "a map"),
    **{key: (lambda v: isinstance(v, dict), "a map") for key in ("parameters", "values", "eval_values", "expected_columns", "execution", "freshness", "grain")},
}


def answer_dir(repo_root: Path, slug: str) -> Path:
    if not SLUG.match(slug):
        raise BadInput(f"slug {slug!r} must match {SLUG.pattern}")
    folder = repo_root / "answers" / slug
    if not folder.is_dir():
        raise BadInput(f"answers/{slug}/ does not exist")
    return folder


def load_question(
    repo_root: Path, slug: str, window_key: WindowKey = "window", *, check_eval: bool = False
) -> Question:
    path = answer_dir(repo_root, slug) / "question.yaml"
    label = f"answers/{slug}/question.yaml"
    if not path.is_file():
        raise BadInput(f"{label} does not exist")
    try:
        authored = path.read_bytes()
        raw = yaml.safe_load(authored.decode("utf-8"))
    except yaml.YAMLError as error:
        raise BadInput(f"{label} is not valid YAML: {' '.join(str(error).split())}") from None
    if not isinstance(raw, dict):
        raise BadInput(f"{label} must be a map with a 'question' key")
    question = _resolve_question(slug, label, raw, authored, window_key)
    if question.reference and not (path.parent / "reference.csv").is_file():
        raise BadInput(f"answers/{slug}/reference.csv does not exist, and {label} has a 'reference'")
    if check_eval and window_key == "window" and "eval_window" in raw:
        _resolve_question(slug, label, raw, authored, "eval_window")
    return question


HEX = re.compile(r"0x[0-9a-fA-F]+")


def input_filters(question: Question) -> dict[str, dict[str, list[str]]]:
    """The filter of each named input, as the dbt var 'inputs'. Staging lowercases EVM addresses, so hex
    goes lowercase. load_question has already refused the values SQL would misread."""
    return {
        item["name"]: {key: [v.lower() if HEX.fullmatch(v) else v for v in values] for key, values in item["filter"].items()}
        for item in question.inputs
        if "name" in item and "filter" in item
    }


def _check_input_filters(inputs: list[dict[str, Any]], label: str) -> None:
    """The values each named filter hands an analysis through input_values, checked before any dbt work."""
    named: dict[str, int] = {}
    for index, item in enumerate(inputs):
        if "name" not in item or "filter" not in item:
            continue
        if item["name"] in named:
            raise BadInput(
                f"{label}: 'inputs[{index}].name' is {item['name']!r}, which 'inputs[{named[item['name']]}]' also has;"
                " two inputs with a filter need two names"
            )
        named[item["name"]] = index
        for key, values in item["filter"].items():
            for value in values:
                if "'" in value or "\\" in value:
                    raise BadInput(f"{label}: 'inputs[{index}].filter.{key}' holds {value!r}, which may not hold ' or \\")
                # A stray space would keep a hex value from matching, and from being lowercased.
                compact = "".join(value.split())
                if value != compact and HEX.fullmatch(compact):
                    raise BadInput(f"{label}: 'inputs[{index}].filter.{key}' holds {value!r}; remove the whitespace")


def _resolve_question(slug: str, label: str, raw: dict, authored: bytes, window_key: WindowKey) -> Question:
    for key, value in raw.items():
        if key not in FIELDS:
            raise BadInput(f"{label}: unknown key {key!r}; allowed keys: {', '.join(FIELDS)}")
        check, kind = FIELDS[key]
        if not check(value):
            raise BadInput(f"{label}: {key!r} must be {kind}")
    if "question" not in raw:
        raise BadInput(f"{label}: 'question' is required")
    if window_key == "eval_window" and "eval_window" not in raw:
        raise BadInput(f"{label} has no 'eval_window'; run bj answer without --eval")
    # Both windows are checked whichever one this run uses.
    blocks = {key: _window_blocks(raw.get(key, {}), label, key) for key in ("window", "eval_window")}
    sources = []
    for index, item in enumerate(raw.get("inputs", [])):
        if "name" in item and (not isinstance(item["name"], str) or not item["name"].strip()):
            raise BadInput(f"{label}: 'inputs[{index}].name' must be a non-empty string")
        if "source" not in item:
            if "filter" in item and not _filter(item["filter"]):
                raise BadInput(f"{label}: 'inputs[{index}].filter' must map keys to lists of quoted strings")
            continue
        if not isinstance(item["source"], str) or not SOURCE.match(item["source"]):
            raise BadInput(f"{label}: 'inputs[{index}].source' must be <source>.<table>")
        wanted = item.get("filter", {})
        if not _filter(wanted):
            raise BadInput(
                f"{label}: 'inputs[{index}].filter' must map keys of addresses.json to lists of quoted addresses"
                " (YAML reads an unquoted 0x... as a number)"
            )
        all_wallets = item.get("all_wallets", False)
        if not isinstance(all_wallets, bool):
            raise BadInput(f"{label}: 'inputs[{index}].all_wallets' must be boolean")
        if all_wallets and "wallets" in wanted:
            raise BadInput(f"{label}: 'inputs[{index}].all_wallets' must be false when filter.wallets is set")
        allow_narrowed = item.get("allow_narrowed", False)
        if not isinstance(allow_narrowed, bool):
            raise BadInput(f"{label}: 'inputs[{index}].allow_narrowed' must be boolean")
        sources.append(SourceInput(item["source"], wanted, all_wallets, allow_narrowed))
    _check_input_filters(raw.get("inputs", []), label)
    resolved_parameters, policy = validate_contracts(raw)
    if "eval_values" in raw:
        evaluation, _ = validate_contracts({**raw, "values": {**raw.get("values", {}), **raw["eval_values"]}})
        if window_key == "eval_window":
            resolved_parameters = evaluation
    if raw.get("parameter_scope") == "token_windows":
        validate_token_scope(resolved_parameters, blocks[window_key], sources, label)
    analysis_names = tuple(raw.get("analyses", ["headline"]))
    for field_name in ("expected_columns", "grain"):
        unknown = set(raw.get(field_name, {})) - set(analysis_names)
        if unknown:
            raise BadInput(f"{label}: {field_name} names undeclared analyses: {', '.join(sorted(unknown))}")
    reference = None
    if "reference" in raw:
        if "eval_window" not in raw:
            raise BadInput(f"{label}: 'reference' needs 'eval_window', the blocks the reference rows cover")
        reference = parse_reference(raw["reference"], analysis_names, label)
    asked = raw.get("asked")
    return Question(
        slug=slug,
        question=raw["question"],
        asked=asked.isoformat() if isinstance(asked, date) else asked,
        definitions=raw.get("definitions", {}),
        alternatives=tuple(raw.get("alternatives", [])),
        window=raw.get(window_key, {}),
        inputs=tuple(raw.get("inputs", [])),
        marts=tuple(raw.get("marts", [])),
        analyses=analysis_names,
        blocks=blocks[window_key],
        sources=tuple(sources),
        window_key=window_key,
        parameters=resolved_parameters,
        expected_columns=raw.get("expected_columns", {}),
        execution=policy,
        freshness=raw.get("freshness", {}),
        grain=raw.get("grain", {}),
        parameter_scope=raw.get("parameter_scope"),
        reference=reference,
        authored_sha256=hashlib.sha256(authored).hexdigest(),
        authored_text=authored.decode("utf-8"),
    )


# The public Question name remains compatible with existing integrations.
AnalysisSpec = Question
