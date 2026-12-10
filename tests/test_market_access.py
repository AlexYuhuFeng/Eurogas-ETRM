"""The market access list: the check, the keys between versions, the export and the command."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from pathlib import Path

from eurogas_etrm import (
    MARKET_ACCESS_CONTRACT_VERSION,
    Access,
    check_access_keys,
    export_access_csv,
    export_access_json,
    read_access_list,
)
from eurogas_etrm.access import COLUMNS, main

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "market_access.example.csv"
HEADER = "access_id,kind,party,status,valid_from,valid_to,party_name,reference\n"


def _codes(text: str) -> list[str]:
    return [problem.code for problem in read_access_list(text).problems]


def test_the_example_file_passes_and_holds_every_kind() -> None:
    access = read_access_list(EXAMPLE.read_text(encoding="utf-8"))
    assert access.ok, [str(problem) for problem in access.problems]
    assert {row.kind for row in access.rows} == {
        "tso",
        "terminal",
        "storage",
        "hub",
        "platform",
        "counterparty",
    }


def test_in_force_needs_active_status_and_a_day_inside_the_dates() -> None:
    access = read_access_list(EXAMPLE.read_text(encoding="utf-8"))
    hubs = {row.party for row in access.in_force(date(2026, 12, 10), "hub")}
    assert hubs == {"TTF", "NBP"}  # THE is suspended
    assert not access.in_force(date(2027, 1, 1), "terminal")  # ended 2026-12-31
    assert access.in_force(date(2026, 12, 31), "terminal")  # the last day counts
    onboarded = {row.party for row in access.in_force(date(2026, 12, 10), "counterparty")}
    assert onboarded == {"example-energy-one"}  # example-gas-two has ended
    row = Access("ACC-X-1", "tso", "Example", "active", valid_from=date(2026, 1, 1))
    assert not row.in_force(date(2025, 12, 31))
    assert row.in_force(date(2026, 1, 1))
    assert not Access("ACC-X-2", "tso", "Example", "pending").in_force(date(2026, 1, 1))


def test_every_problem_is_reported_with_its_line_and_the_row_is_left_out() -> None:
    text = HEADER + (
        "ACC-1,tso,Example Grid,active,,,,\n"
        "ac,tso,Example Grid Two,active,,,,\n"
        "ACC-3,pipeline,Example,active,,,,\n"
        "ACC-4,tso,,active,,,,\n"
        "ACC-5,tso,Example Five,live,,,,\n"
        "ACC-6,tso,Example Six,active,2026-13-01,,,\n"
        "ACC-7,tso,Example Seven,active,2026-02-01,2026-01-01,,\n"
        "ACC-8,hub,the title transfer facility,active,,,,\n"
        "ACC-1,tso,Example Nine,active,,,,\n"
    )
    access = read_access_list(text)
    assert [(problem.line, problem.code) for problem in access.problems] == [
        (3, "key_invalid"),
        (4, "kind_invalid"),
        (5, "value_required"),
        (6, "status_invalid"),
        (7, "date_invalid"),
        (8, "dates_reversed"),
        (9, "party_invalid"),
        (10, "key_repeated"),
    ]
    assert [row.access_id for row in access.rows] == ["ACC-1"]
    assert "line 3" in str(access.problems[0])


def test_the_same_access_twice_for_the_same_days_is_refused_but_not_one_after_another() -> None:
    twice = HEADER + (
        "ACC-1,tso,Example Grid,active,2026-01-01,,,\n"
        "ACC-2,tso,example grid,pending,2026-06-01,,,\n"
    )
    assert _codes(twice) == ["access_repeated"]
    in_turn = HEADER + (
        "ACC-1,tso,Example Grid,active,2025-01-01,2025-12-31,,\n"
        "ACC-2,tso,Example Grid,active,2026-01-01,,,\n"
        "ACC-3,tso,Example Grid,ended,2020-01-01,,,\n"
    )
    assert read_access_list(in_turn).ok


def test_a_file_with_a_secret_or_bank_column_is_refused_whole() -> None:
    for column in ("password", "api_key", "portal_token", "iban", "account_number"):
        text = f"access_id,kind,party,status,{column}\nACC-1,tso,Example,active,x\n"
        access = read_access_list(text)
        assert [problem.code for problem in access.problems] == ["column_forbidden"], column
        assert access.rows == ()
    assert _codes("access_id,kind,party,status,colour\nACC-1,tso,Example,active,red\n") == [
        "column_unknown"
    ]
    assert _codes("access_id,kind,party\nACC-1,tso,Example\n") == ["column_missing"]
    assert _codes("") == ["file_empty"]


def test_optional_columns_may_be_left_out_and_a_byte_order_mark_is_accepted() -> None:
    access = read_access_list("﻿access_id,kind,party,status\nacc-hub-1,HUB,ttf,ACTIVE\n")
    assert access.ok
    assert access.rows == (Access("ACC-HUB-1", "hub", "TTF", "active"),)


def test_a_key_never_disappears_and_never_changes_its_meaning() -> None:
    before = read_access_list(
        HEADER + "ACC-1,tso,Example Grid,active,,,,\nACC-2,hub,TTF,active,,,,\n"
    )
    ended = read_access_list(
        HEADER + "ACC-1,tso,Example Grid,ended,,2026-11-30,,\nACC-2,hub,TTF,active,,,,\n"
    )
    assert check_access_keys(before, ended) == ()
    gone = read_access_list(HEADER + "ACC-2,hub,TTF,active,,,,\n")
    assert [(p.code, p.access_id) for p in check_access_keys(before, gone)] == [
        ("key_removed", "ACC-1")
    ]
    reused = read_access_list(
        HEADER + "ACC-1,tso,Example Other,active,,,,\nACC-2,hub,TTF,active,,,,\n"
    )
    assert [(p.code, p.access_id) for p in check_access_keys(before, reused)] == [
        ("key_reused", "ACC-1")
    ]


def test_the_export_is_the_contract_columns_in_a_fixed_order_and_reads_back_the_same() -> None:
    access = read_access_list(EXAMPLE.read_text(encoding="utf-8"))
    text = export_access_csv(access.rows)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == list(COLUMNS)
    assert [row["kind"] for row in rows][:3] == ["tso", "tso", "tso"]
    assert export_access_csv(reversed(access.rows)) == text  # order does not depend on the file
    again = read_access_list(text)
    assert again.ok and set(again.rows) == set(access.rows)

    document = json.loads(export_access_json(access.rows))
    assert document["contract"] == MARKET_ACCESS_CONTRACT_VERSION == "etrm.market_access.v1"
    assert document["key"] == "access_id"
    assert document["rows"] == rows


def test_the_command_checks_exports_and_shows(tmp_path, capsys) -> None:
    assert main(["check", str(EXAMPLE)]) == 0
    assert "11 row(s), no problems" in capsys.readouterr().out

    out = tmp_path / "market_access.csv"
    assert main(["export", str(EXAMPLE), "--out", str(out)]) == 0
    capsys.readouterr()
    assert read_access_list(out.read_text(encoding="utf-8")).ok

    assert main(["export", str(EXAMPLE), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["contract"] == "etrm.market_access.v1"

    assert main(["show", str(EXAMPLE), "--on", "2026-12-10"]) == 0
    shown = capsys.readouterr().out
    assert "hub: NBP, TTF" in shown
    assert "platform: Example Capacity Platform" in shown

    bad = tmp_path / "bad.csv"
    bad.write_text(HEADER + "ACC-1,tso,Example,live,,,,\n", encoding="utf-8")
    assert main(["export", str(bad), "--out", str(tmp_path / "never.csv")]) == 1
    assert not (tmp_path / "never.csv").exists()
    assert "status_invalid" in capsys.readouterr().err

    shorter = tmp_path / "shorter.csv"
    shorter.write_text(HEADER + "ACC-HUB-0001,hub,TTF,active,,,,\n", encoding="utf-8")
    assert main(["check", str(shorter), "--previous", str(EXAMPLE)]) == 1
    assert "key_removed" in capsys.readouterr().err
