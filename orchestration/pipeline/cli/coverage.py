"""bj coverage: committed block intervals and the source contracts that actually produced them."""

import json
import os
import re
import hashlib
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import psycopg2

from pipeline.cli import BadInput, require_env
from pipeline.sources import SOURCES_FILE, SourceEntry, read_sources
from pipeline.warehouse import read_cursor, read_coverage, read_configuration_cursor
from pipeline.source_config import JS_WHITESPACE, source_env_values


def recorded_value(key: str, value: str, case_sensitive: frozenset[str]) -> str:
    """A filter value as ingestion records it: as written under a case-sensitive key, such as
    HyperCore's coin names, and lowercased under any other key, which holds addresses."""
    return value if key in case_sensitive else value.lower()


@dataclass(frozen=True)
class ScopeCoverage:
    """One load scope of a source, read as the configuration ingestion records for it."""
    name: str
    start_block: int
    start_block_file: str
    cursor: int | None
    filter: dict[str, list[str]]


@dataclass(frozen=True)
class Coverage:
    source: str
    table: str
    raw_table: str
    start_block: int
    start_block_file: str
    cursor: int | None
    filter: dict[str, list[str]]
    # None preserves the public constructor's legacy in-memory contract. read() always supplies
    # actual evidence, including an empty tuple for an untracked legacy warehouse.
    evidence: tuple[dict[str, Any], ...] | None = None
    dataset_hash: str | None = None
    settings: dict[str, int] | None = None
    supported_filters: frozenset[str] | None = None
    case_sensitive: frozenset[str] = frozenset()
    unrestricted: frozenset[str] = frozenset()
    scopes: tuple[ScopeCoverage, ...] = ()

    @property
    def name(self) -> str:
        return f"{self.source}.{self.table}"

    @property
    def covered(self) -> tuple[int, int] | None:
        if self.evidence is not None:
            ranges = self.verified_ranges(self.filter)
            return ranges[0] if len(ranges) == 1 else None
        return (self.start_block, self.cursor) if self.cursor is not None else None

    def recorded(self, key: str, values: Iterable[str]) -> set[str]:
        """The values as ingestion records them under this key."""
        return {recorded_value(key, value, self.case_sensitive) for value in values}

    def verified_ranges(
        self, wanted: dict[str, list[str]], *, all_wallets: bool = False,
    ) -> list[tuple[int, int]]:
        if self.supported_filters is not None and not wanted.keys() <= self.supported_filters:
            return []
        # Older versions wrote multiple datasets into one raw table with overlapping event IDs.
        evidence = self.evidence or ()
        if len({item["config"]["datasetHash"] for item in evidence}) > 1:
            return []
        required_pool_start = (self.settings or {}).get("POOLS_START_BLOCK")
        ranges = []
        for item in evidence:
            config = item["config"]
            if not item["verified"] or (self.dataset_hash is not None and config["datasetHash"] != self.dataset_hash):
                continue
            if required_pool_start is not None:
                pool_start = config.get("settings", {}).get("POOLS_START_BLOCK")
                if config.get("version") != 2 or pool_start is None or pool_start > required_pool_start:
                    continue
            loaded = config["filter"]
            if all_wallets and ("wallets" in loaded or "wallets" not in config["unrestricted"]):
                continue
            if self.supported_filters is not None:
                loaded = {key: values for key, values in loaded.items() if key in self.supported_filters}
            # Removing an optional restriction requests all values; a previous restricted
            # generation cannot establish that coverage merely because the key is absent now.
            if any(key not in wanted for key in loaded):
                continue
            if any(key not in loaded and key not in config["unrestricted"]
                   or key in loaded and not self.recorded(key, values) <= set(loaded[key])
                   for key, values in wanted.items()):
                continue
            first = max(item["first"], config["startBlock"])
            if first <= item["last"]:
                ranges.append((first, item["last"]))
        merged = []
        for first, last in sorted(ranges):
            if merged and first <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
            else:
                merged.append((first, last))
        return merged

    def unnamed_keys(self, wanted: dict[str, list[str]], *, all_wallets: bool = False) -> list[str]:
        """The filter keys that a verified load of this dataset restricts and `wanted` does not name.
        `verified_ranges` skips such a load; this says which keys to name. It drops the same keys
        the source no longer reads, and `wallets` when the question asks for all wallets."""
        unnamed: set[str] = set()
        for item in self.evidence or ():
            config = item["config"]
            if not item["verified"] or (self.dataset_hash is not None and config["datasetHash"] != self.dataset_hash):
                continue
            for key in config["filter"]:
                if self.supported_filters is not None and key not in self.supported_filters:
                    continue
                if key not in wanted and not (all_wallets and key == "wallets"):
                    unnamed.add(key)
        return sorted(unnamed)

    def gaps(self, blocks: tuple[int, int], wanted: dict[str, list[str]], *, all_wallets: bool = False) -> list[str]:
        """What the loaded data lacks for these blocks and this subset of addresses.json. Empty when it has it all."""
        first, last = blocks
        if self.evidence is not None:
            ranges = self.verified_ranges(wanted, all_wallets=all_wallets)
            if any(begin <= first and end >= last for begin, end in ranges):
                return []
            unnamed = self.unnamed_keys(wanted, all_wallets=all_wallets)
            # An empty list stands for values each load holds: the hint shows only when naming the
            # keys would cover the window, not when the loads stop short of it anyway.
            named = self.verified_ranges({**wanted, **dict.fromkeys(unnamed, [])}, all_wallets=all_wallets)
            if unnamed and any(begin <= first and end >= last for begin, end in named):
                keys = ", ".join(unnamed)
                return [f"the recorded loads restrict {keys}, which the input's filter does not name; "
                        f"add {keys} to the input's filter in question.yaml"]
            return [f"no verified ingestion contract covers blocks {first}–{last} and the requested filters; "
                    "legacy or changed-filter history needs a SOURCE_BACKFILL_ID backfill"]
        gaps = []
        if self.start_block > first:
            gaps.append(f"START_BLOCK {self.start_block} is after {first}")
        if self.cursor is None:
            gaps.append("no run has saved a cursor")
        elif self.cursor < last:
            gaps.append(f"cursor {self.cursor} is before {last}")
        if all_wallets:
            if "wallets" not in self.unrestricted:
                gaps.append(f"unrestricted wallet coverage is unknown for {self.name}")
            elif "wallets" in self.filter:
                gaps.append("addresses.json restricts wallets but the question requires all wallets")
        for key, values in wanted.items():
            if key not in self.filter:
                if key == "wallets" and "wallets" in self.unrestricted:
                    continue
                gaps.append(f"addresses.json has no {key!r}")
                continue
            loaded = self.recorded(key, self.filter[key])
            missing = [value for value in values if recorded_value(key, value, self.case_sensitive) not in loaded]
            if missing:
                gaps.append(f"{key} not in addresses.json: {', '.join(missing)}")
        return gaps

    def proven(self, wanted: dict[str, list[str]], *, all_wallets: bool = False) -> dict[str, Any]:
        """to_json(), with the filter and blocks the recorded loads prove for `wanted` in place of
        addresses.json's. Without records, the cursor's blocks under the file's filter, narrowed by `wanted`."""
        if self.evidence is None:
            wanted = {**self.filter, **wanted}
            ranges = [self.covered] if self.covered and not self.gaps(self.covered, wanted, all_wallets=all_wallets) else []
        else:
            ranges = self.verified_ranges(wanted, all_wallets=all_wallets)
        result = {**self.to_json(), "filter": wanted, "covered": list(ranges[0]) if len(ranges) == 1 else None,
                  "verified_ranges": [list(pair) for pair in ranges]}
        if self.evidence is not None:
            result["provenance"] = "verified" if result["covered"] else "unverified"
        return result

    def to_json(self) -> dict[str, Any]:
        result = {
            "source": self.name,
            "raw_table": self.raw_table,
            "start_block": self.start_block,
            "start_block_file": self.start_block_file,
            "cursor": self.cursor,
            "filter": self.filter,
            "covered": list(self.covered) if self.covered else None,
        }
        if self.evidence is not None:
            result.update(provenance="verified" if self.covered else "unverified",
                          verified_ranges=[list(pair) for pair in self.verified_ranges(self.filter)],
                          generations=list(self.evidence))
        if self.scopes:
            result["scopes"] = [asdict(scope) for scope in self.scopes]
        return result


def folders(repo_root: Path) -> dict[str, Path]:
    """Every source in sources.json, as <source>.<table>, with the folder of its .env.example and
    addresses.json: its package, or the chain's folder in a package that loads several chains."""
    return {
        f"{entry.name}.{entry.table}": entry.folder(repo_root)
        for entry in read_sources((repo_root / SOURCES_FILE).read_text())
    }


def sources(repo_root: Path) -> list[str]:
    """Every source in sources.json, as <source>.<table>."""
    return list(folders(repo_root))


def stream_sources(repo_root: Path) -> list[str]:
    """The sources that are stream sources: those whose .env.example sets START_BLOCK.
    A stream source needs a first block; a call source reads at one block, or at the tip."""
    return [
        name
        for name, folder in folders(repo_root).items()
        if source_env_values(folder / ".env.example").get("START_BLOCK")
    ]


def settings_paths(folder: Path, scope: Path | None = None) -> list[Path]:
    """The env files ingestion's loadEnv reads after the environment, first to win."""
    paths = [folder / ".env", folder / ".env.example"]
    if scope is not None:
        paths = [scope / ".env", scope / ".env.example", *paths]
    if folder.parent.name == "chains":
        paths.append(folder.parents[1] / ".env")
    return paths


def start_block(repo_root: Path, folder: Path, scope: Path | None = None) -> tuple[int, str]:
    """The effective START_BLOCK and its origin, including process overrides as ingestion reads them.

    A scope's files come right after the environment. A chain's files precede the package .env. Keep the example fallback for an uninstalled checkout.
    An explicitly empty value wins in dotenv, then loadEnv removes it before validating the required
    START_BLOCK. It must therefore fail here, rather than fall back and claim an earlier start.
    """
    candidates = [("environment", os.environ.get("START_BLOCK"))]
    paths = settings_paths(folder, scope)
    candidates.extend(
        (str(path.relative_to(repo_root)), source_env_values(path).get("START_BLOCK"))
        for path in paths
    )
    for origin, value in candidates:
        if value is not None:
            return parse_start_block(value, origin), origin
    raise BadInput(f"{folder.relative_to(repo_root)} sets no START_BLOCK in .env or .env.example")


def parse_start_block(value: str, origin: str) -> int:
    """Match ingestion's Number coercion and Zod nonnegative safe-integer validation.

    Restrict the syntax before float/int: Python also accepts underscores, which Number rejects.
    loadEnv removes an empty string, but a whitespace-only value reaches Number and becomes zero.
    """
    text = value.strip(JS_WHITESPACE)
    try:
        if not value:
            raise ValueError
        if not text:
            number = 0.0
        elif re.fullmatch(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)", text):
            number = float(int(text, 0))
        elif re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
            number = float(text)
        else:
            raise ValueError
        if not number.is_integer() or not 0 <= number <= 2**53 - 1:
            raise ValueError
        return int(number)
    except (ValueError, OverflowError):
        raise BadInput(f"START_BLOCK in {origin} must be a whole block number from 0 to 2^53 - 1") from None


def address_filter(repo_root: Path, folder: Path, *, optional_wallets: bool = False,
                   supported: frozenset[str] | None = None) -> dict[str, list[str]]:
    path = folder / "addresses.json"
    label = path.relative_to(repo_root)
    try:
        addresses = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise BadInput(f"could not read {label}: {error}") from None
    if not isinstance(addresses, dict):
        raise BadInput(f"{label} must map each key to an address or a list of addresses")
    if supported is not None:
        addresses = {key: values for key, values in addresses.items() if key in supported}
    if optional_wallets and "wallets" in addresses:
        wallets = addresses["wallets"]
        if not isinstance(wallets, list) or not wallets or not all(isinstance(w, str) and w for w in wallets):
            raise BadInput(f"{label}: wallets must be a nonempty list of addresses; omit it to read every wallet")
    # A source may name one contract per key, such as polygon-polymarket-ctf's conditional_tokens.
    lists = {key: [values] if isinstance(values, str) else values for key, values in addresses.items()}
    if not all(isinstance(values, list) and all(isinstance(value, str) for value in values) for values in lists.values()):
        raise BadInput(f"{label} must map each key to an address or a list of addresses")
    return lists


def configuration(repo_root: Path, entry: SourceEntry, scope: str | None = None
                  ) -> tuple[dict[str, Any], int, str, dict[str, list[str]]]:
    """The configuration ingestion records for this source, as it runs with SOURCE_SCOPE=<scope> or
    without a scope; the start block and the file that sets it; and the filter as addresses.json writes it."""
    folder = entry.folder(repo_root)
    scope_folder = folder / "scopes" / scope if scope else None
    contract = entry.coverage or {}
    supported = frozenset(contract["filters"]) if "filters" in contract else None
    case_sensitive = frozenset(contract.get("caseSensitive", []))
    unrestricted = contract.get("unrestricted", [])
    block, block_file = start_block(repo_root, folder, scope_folder)
    loaded_filter = address_filter(repo_root, scope_folder or folder, supported=supported,
                                   optional_wallets="wallets" in unrestricted)
    settings = {}
    for path in reversed(settings_paths(folder, scope_folder)):
        settings.update(source_env_values(path))
    settings.update(os.environ)
    portal = settings.get("PORTAL_URL") or contract.get("defaultPortalUrl")
    dataset_hash = hashlib.sha256(portal.encode()).hexdigest() if portal else ""
    pool_start = settings.get("POOLS_START_BLOCK")
    contract_settings = dict(contract.get("defaults", {}))
    if "POOLS_START_BLOCK" in contract_settings and pool_start:
        contract_settings["POOLS_START_BLOCK"] = parse_start_block(pool_start, "POOLS_START_BLOCK")
    version = 2 if "POOLS_START_BLOCK" in contract_settings else 1
    expected = dict(version=version, source=entry.name, table=entry.table, startBlock=block, datasetHash=dataset_hash,
                    filter={key: sorted({recorded_value(key, value, case_sensitive) for value in values})
                            for key, values in loaded_filter.items()},
                    unrestricted=unrestricted, settings=contract_settings)
    if settings.get("SOURCE_BACKFILL_ID"):
        expected["backfill"] = settings["SOURCE_BACKFILL_ID"]
    return expected, block, block_file, loaded_filter


def read(repo_root: Path, name: str) -> Coverage:
    source, table = name.split(".")
    entry = next(entry for entry in read_sources((repo_root / SOURCES_FILE).read_text())
                 if (entry.name, entry.table) == (source, table))
    contract = entry.coverage or {}
    supported = frozenset(contract["filters"]) if "filters" in contract else None
    case_sensitive = frozenset(contract.get("caseSensitive", []))
    unrestricted = contract.get("unrestricted", [])
    schema = os.environ["RAW_SCHEMA"]
    # Only the error type: a driver message can name the warehouse host, port, user and database.
    try:
        cursor = read_cursor(f"{source}_{table}")
    except psycopg2.Error as error:
        raise BadInput(f"could not read the cursor in {schema}._sync ({type(error).__name__})") from None
    expected, block, block_file, loaded_filter = configuration(repo_root, entry)
    try:
        evidence = tuple(read_coverage(f"{source}_{table}"))
    except psycopg2.Error as error:
        raise BadInput(f"could not read ingestion provenance in {schema} ({type(error).__name__})") from None

    def configuration_cursor(config: dict[str, Any]) -> tuple[bool, int | None]:
        try:
            return read_configuration_cursor(f"{source}_{table}", config)
        except psycopg2.Error as error:
            raise BadInput(f"could not read the configuration cursor in {schema} ({type(error).__name__})") from None

    tracked, current_cursor = configuration_cursor(expected)
    if tracked:
        cursor = current_cursor
    scopes = []
    for scope in entry.scopes(repo_root):
        config, scope_block, scope_file, scope_filter = configuration(repo_root, entry, scope)
        # Never the standing cursor: a scope has a cursor of its own, or none yet.
        scope_tracked, scope_cursor = configuration_cursor(config)
        scopes.append(ScopeCoverage(scope, scope_block, scope_file, scope_cursor if scope_tracked else None, scope_filter))
    return Coverage(source, table, f"{schema}.{source}_{table}", block, block_file, cursor, loaded_filter,
                    evidence, expected["datasetHash"], expected["settings"], supported, case_sensitive,
                    frozenset(unrestricted), tuple(scopes))


def run(repo_root: Path, name: str | None) -> int:
    streams = stream_sources(repo_root)
    if name is not None and name not in streams:
        raise BadInput(f"{name!r} is not a stream source; stream sources: {', '.join(streams) or 'none'}")
    require_env()
    coverages = [read(repo_root, stream).to_json() for stream in ([name] if name else streams)]
    print(json.dumps(coverages[0] if name else coverages, indent=2))
    return 0
