"""The ETRM's files against the contracts it shares with EurogasNexus Core.

``contracts/`` holds a pinned copy of the files Eurogas Nexus publishes (copied from
Eurogas-Nexus ``contracts/``): the machine-readable contract of ``etrm.bookings.v1`` and
``etrm.market_access.v1`` and one invented sample of each. Update the copies and the hashes
below together with the Nexus ``tests/contract/test_shared_file_contracts.py`` pins.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from eurogas_etrm.access import (
    COLUMNS,
    MARKET_ACCESS_CONTRACT_VERSION,
    export_csv,
    export_json,
    read,
)

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
EXAMPLE = ROOT / "examples" / "market_access.example.csv"

# SHA-256 of each file as copied from Eurogas-Nexus contracts/. Same values as the Nexus pins.
PINNED_SHA256 = {
    "etrm.bookings.v1.json": (
        "c83530f1299cfc68ec70abb98832ccc03e1d984707767de5648632594718f2e3"
    ),
    "etrm.bookings.v1.sample.csv": (
        "a477c1d32d2e05c5326bff7121b74e7808a543e1266991223b4f6a37b131b39d"
    ),
    "etrm.market_access.v1.json": (
        "040109495f7615796d6d90cb984a603a273d3dbcfdc539026733a76ff6cec658"
    ),
    "etrm.market_access.v1.sample.csv": (
        "d124477847c012bd6f00da70348aeeef178901d37bb6cc637387be5c14000441"
    ),
}


def _contract(contract_id: str) -> dict:
    return json.loads((CONTRACTS / f"{contract_id}.json").read_text(encoding="utf-8"))


def _header(text: str) -> list[str]:
    return next(csv.reader(io.StringIO(text)))


def _names(contract: dict) -> list[str]:
    return [column["name"] for column in contract["columns"]]


@pytest.mark.parametrize("name", sorted(PINNED_SHA256))
def test_pinned_copy_is_unchanged(name: str) -> None:
    digest = hashlib.sha256((CONTRACTS / name).read_bytes()).hexdigest()
    assert digest == PINNED_SHA256[name], (
        f"contracts/{name} changed without its pin: it is copied from Eurogas-Nexus "
        "contracts/; update both together (copy the file and the pin here and in Nexus)"
    )


def test_every_pinned_file_is_listed() -> None:
    assert {path.name for path in CONTRACTS.iterdir()} == set(PINNED_SHA256)


def test_contract_version_is_the_one_the_export_names() -> None:
    assert _contract("etrm.market_access.v1")["contract_id"] == MARKET_ACCESS_CONTRACT_VERSION


def test_export_header_is_the_market_access_contract_in_order() -> None:
    contract = _contract("etrm.market_access.v1")
    header = _header(export_csv([]))
    assert header == _names(contract) == list(COLUMNS)
    assert set(contract["required_columns"]) <= set(header)
    assert not set(header) & set(contract["forbidden_columns"])


def test_export_of_the_example_rows_matches_the_contract() -> None:
    contract = _contract("etrm.market_access.v1")
    access = read(EXAMPLE.read_text(encoding="utf-8"))
    assert access.ok and access.rows
    text = export_csv(access.rows)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == len(access.rows)
    assert list(rows[0]) == _names(contract)
    for row in rows:
        assert all(row[name] for name in contract["required_columns"])
    assert json.loads(export_json(access.rows))["columns"] == _names(contract)


def test_market_access_sample_is_readable_and_matches_the_example() -> None:
    contract = _contract("etrm.market_access.v1")
    sample = (CONTRACTS / contract["sample_file"]).read_text(encoding="utf-8")
    assert _header(sample) == _names(contract)
    assert read(sample).ok
    assert sample == EXAMPLE.read_text(encoding="utf-8")


def test_bookings_sample_header_matches_the_contract() -> None:
    # This repository writes no bookings file (the bookings come from the firm's trade system):
    # only the pinned sample is held against the contract.
    contract = _contract("etrm.bookings.v1")
    sample = (CONTRACTS / contract["sample_file"]).read_text(encoding="utf-8")
    header = _header(sample)
    assert header == _names(contract)
    assert set(contract["required_columns"]) <= set(header)
    rows = list(csv.DictReader(io.StringIO(sample)))
    assert rows and all(row[name] for row in rows for name in contract["required_columns"])
